"""A small reader of shell command lines for guard.py.

parse(text) gives a list: a Cmd for each simple command and a nested list for each ( ... ).
Quoted text and here-documents stay text; $(...) and `...` inside them are commands and go to Cmd.subs.
An expansion ($X, $(...), `...`) stays in its word between two NUL characters, so guard.py can see it.
"""
import re

MARK = "\0"
BLANK = " \t\r"
WORD_END = BLANK + "\n;&|()<>"
PLAIN = re.compile(r"""[^\s;&|()<>'"\\$`]+""")
QUOTED = re.compile(r'[^"\\$`]+')
CONTROL = re.compile(r"\|\||&&|\|&?|;[;&]*|&")
REDIRECT = re.compile(r"&>>?|<<<|<<-?|<>|<&|>>|>&|>\||<|>")
DELIMITER = re.compile(r"""(?:'[^']*'|"[^"]*"|\\.|[^\s;&|<>()'"\\])+""")
NAME = re.compile(r"\$(?:[A-Za-z_]\w*|[0-9@*#?$!-])")
ANSI = re.compile(r"\$'((?:\\.|[^'\\])*)'?", re.S)
BACKTICKS = re.compile(r"`((?:\\.|[^`\\])*)`?", re.S)


class Cmd:
    def __init__(self, before=None):
        self.words, self.subs, self.stdin = [], [], []
        self.before = before  # the command that pipes into this one


def parse(text):
    return Reader(text).items(None)


class Reader:
    def __init__(self, text):
        self.s, self.i, self.waiting = text.replace(MARK, "").replace("\\\n", ""), 0, []

    def items(self, end):
        """Read commands to the closing `end`, or to the end of the text."""
        s, out, cmd = self.s, [], Cmd()

        def close(pipe=False):
            nonlocal cmd
            if cmd.words or cmd.subs or cmd.stdin or cmd in [w[0] for w in self.waiting]:
                out.append(cmd)
            cmd = Cmd(cmd if pipe else None)
        while self.i < len(s):
            c = s[self.i]
            if c in BLANK:
                self.i += 1
            elif c == "\n":
                self.i += 1
                self.here_documents()
                if cmd.words or cmd.subs or cmd.stdin:
                    close()
            elif c == "#":
                self.i = s.find("\n", self.i) if "\n" in s[self.i:] else len(s)
            elif c == ")":
                self.i += 1
                if end:
                    break
                close()
            elif c == "(":
                self.i += 1
                close()
                out.append(self.items(")"))
            elif c in "<>" or s.startswith("&>", self.i):
                self.redirect(cmd)
            elif c in ";&|":
                op = CONTROL.match(s, self.i)
                self.i = op.end()
                close(pipe=op.group() in ("|", "|&"))
            else:
                word = self.word(cmd)
                if not (word.isdigit() and s[self.i:self.i + 1] in ("<", ">")):  # 2>&1
                    cmd.words.append(word)
        close()
        return out

    def redirect(self, cmd):
        s = self.s
        if s.startswith(("<(", ">("), self.i):
            self.i += 2
            cmd.subs.append(self.items(")"))
            cmd.words.append(MARK + "<()" + MARK)
            return
        op = REDIRECT.match(s, self.i)
        self.i = op.end()
        while s[self.i:self.i + 1] in (" ", "\t"):
            self.i += 1
        if op.group() in ("<<", "<<-"):
            m = DELIMITER.match(s, self.i)
            if m:
                self.i = m.end()
                self.waiting.append((cmd, m.group(), op.group() == "<<-"))
        elif not s.startswith(("<", ">"), self.i):
            word = self.word(cmd)
            if op.group() == "<<<":
                cmd.stdin.append(word.replace(MARK, ""))

    def here_documents(self):
        waiting, self.waiting = self.waiting, []
        for cmd, raw, tabs in waiting:
            word = re.sub(r"['\"\\]", "", raw)
            m = re.compile(r"^%s%s$" % (r"\t*" if tabs else "", re.escape(word)), re.M).search(self.s, self.i)
            if not m:
                continue  # no end: read the text as commands, so that nothing hides in it
            body, self.i = self.s[self.i:m.start()], m.end()
            cmd.stdin.append(body)
            if raw == word:  # not quoted: the shell expands it
                Reader(body).quoted([], cmd, None)

    def word(self, cmd):
        s, buf = self.s, []
        while self.i < len(s) and s[self.i] not in WORD_END:
            c = s[self.i]
            if c == "'":
                j = s.find("'", self.i + 1)
                j = len(s) if j < 0 else j
                buf.append(s[self.i + 1:j])
                self.i = j + 1
            elif c == '"':
                self.i += 1
                self.quoted(buf, cmd, '"')
            elif c == "\\":
                buf.append(s[self.i + 1:self.i + 2])
                self.i += 2
            elif c == "$":
                self.dollar(buf, cmd, False)
            elif c == "`":
                self.backticks(buf, cmd)
            else:
                m = PLAIN.match(s, self.i)
                buf.append(m.group() if m else c)
                self.i = m.end() if m else self.i + 1
        return "".join(buf)

    def quoted(self, buf, cmd, end):
        """Read text in double quotes to `end`; with end None the whole text (a here-document)."""
        s = self.s
        while self.i < len(s):
            c = s[self.i]
            if c == end:
                self.i += 1
                return
            if c == "\\":
                buf.append(s[self.i + 1:self.i + 2] if s[self.i + 1:self.i + 2] in ('"', "$", "`", "\\")
                           else s[self.i:self.i + 2])
                self.i += 2
            elif c == "$":
                self.dollar(buf, cmd, True)
            elif c == "`":
                self.backticks(buf, cmd)
            else:
                m = QUOTED.match(s, self.i)
                buf.append(m.group() if m else c)
                self.i = m.end() if m else self.i + 1

    def backticks(self, buf, cmd):
        m = BACKTICKS.match(self.s, self.i)
        self.i = m.end()
        inner = re.sub(r"\\([`$\\])", r"\1", m.group(1))
        cmd.subs.append(parse(inner))
        buf.append(MARK + "$(" + inner + ")" + MARK)

    def dollar(self, buf, cmd, in_quotes):
        s, start = self.s, self.i
        if s.startswith("$(", start):
            self.i += 2
            cmd.subs.append(self.items(")"))
        elif s.startswith("${", start):
            self.i += 2
            while self.i < len(s) and s[self.i] != "}":
                if s[self.i] == "$":
                    self.dollar([], cmd, True)
                elif s[self.i] == "`":
                    self.backticks([], cmd)
                else:
                    self.i += 2 if s[self.i] == "\\" else 1
            self.i += 1
        elif s.startswith("$'", start) and not in_quotes:
            m = ANSI.match(s, start)
            self.i = m.end()
            buf.append(re.sub(r"\\(.)", lambda e: {"n": "\n", "t": "\t"}.get(e.group(1), e.group(1)),
                              m.group(1), flags=re.S))
            return
        else:
            m = NAME.match(s, start)
            self.i = m.end() if m else start + 1
            if not m:
                buf.append("" if s.startswith('$"', start) and not in_quotes else "$")
                return
        buf.append(MARK + s[start:self.i] + MARK)
