#!/usr/bin/env python3
"""devkit shell analyzer: the simple commands that a shell command line can run.

One analyzer for the devkit hooks that read shell commands (core/hooks/project_rules_hook.py,
and a generated copy in plugins/devkit-cloudflare/hooks/ for red_list_cf.py). It is a port of
the tokenizer of adapters/opencode/devkit.js (tokenizeShell, commandForms), with these
additions: heredoc bodies are read (an unquoted body is scanned for substitutions), `sh -c`,
`bash -c` and `eval` bodies are analyzed as commands, env -S strings are split with env's own
rules, wrapper options that take a value are known, and arithmetic is unresolved only when it
holds a command.

API:
  analyze(text) -> Analysis
    .commands    each simple command that can run (Command), in source order; the commands
                 of a substitution come before the command that holds it.
    .unresolved  why parts of the text cannot be resolved (an open quote, nesting deeper than
                 MAX_NESTING, an `sh -c` or `eval` body or an env -S string built at run time,
                 a command inside arithmetic or ${...}, case/coproc/function). A caller that
                 must fail toward blocking treats any reason as a match.
  opaque(analysis) -> str: the first unresolved reason, or a reason for a primary command
                 whose command word is built at run time, has a glob or brace expansion; "".

Command:
  argv       the words after quote removal ($'..' decoded; a run-time part keeps its source
             text, such as "$X" or "$(date)"), without redirections, leading VAR=value words,
             reserved words (if, then, do, ...) and precommands (env, sudo, timeout, nohup,
             xargs, ...) with their options.
  dynamic    one bool per argv word: the shell builds the word at run time.
  assigns    the VAR=value words that were removed (also those after env).
  chdir      folders from `env -C dir` / `sudo -D dir` of the wrappers, outermost first; None
             for a folder built at run time. `cd` is left to the caller (a Command "cd ...").
  scope      a tuple that names the subshell of the command: () is the main shell; a command
             in (...), $(...), a backtick or an `sh -c` body has a longer tuple. A `cd` changes
             the folder of later commands whose scope starts with its own scope.
  primary    True for the command as the shell runs it. After a precommand, each later word
             is also given as a command (primary False), because an unknown option of the
             precommand may take a value: such guesses only add checks.
  xargs      True after xargs: the command also gets arguments from stdin.
  redirects  [(operator, target)] of the command.

Docs: bash(1) QUOTING, Here Documents, SHELL GRAMMAR (https://www.gnu.org/software/bash/
manual/bash.html); env -S, -C (https://www.gnu.org/software/coreutils/manual/html_node/
env-invocation.html).

Python 3.9, standard library only.
"""
import os
import re

MAX_NESTING = 8          # levels of (...), $(...), backticks, sh -c, eval and env -S bodies

# Words before the real command that only change how it runs (OpenCode scan.ts
# BASH_PRECOMMANDS, ZSH_PRECOMMANDS), plus common wrappers that run their arguments.
PRECOMMANDS = {"builtin", "command", "time", "!", "noglob", "nocorrect", "exec", "-", "nohup",
               "env", "sudo", "doas", "xargs", "nice", "timeout", "stdbuf", "ionice",
               "caffeinate", "setsid", "cross-env"}
SHELLS = {"sh", "bash", "zsh", "dash", "ksh", "fish"}
# Reserved words that open, continue or close a compound command; the command after them runs.
KEYWORDS = {"if", "then", "else", "elif", "fi", "do", "done", "while", "until", "for", "select",
            "esac", "{", "}"}
UNMODELLED_HEADS = {"case", "coproc", "function"}
# Precommand options: (short letters that take a value, long names that take a value, all long
# names for unique-prefix matching (env only; others need the full name)).
_OPTIONS = {
    "env": ("uCSa", {"unset", "chdir", "split-string", "argv0"},
            {"ignore-environment", "null", "unset", "chdir", "split-string", "argv0",
             "block-signal", "default-signal", "ignore-signal", "list-signal-handling", "debug",
             "help", "version"}),
    "sudo": ("ugChprtUDRT", {"user", "group", "close-from", "host", "prompt", "role", "type",
                             "other-user", "chdir", "chroot", "command-timeout"}, None),
    "doas": ("uC", set(), None),
    "timeout": ("sk", {"signal", "kill-after"}, None),
    "xargs": ("InPdLsEa", {"max-args", "max-procs", "delimiter", "max-lines", "max-chars", "eof",
                           "arg-file", "replace", "process-slot-var"}, None),
    "stdbuf": ("ioe", {"input", "output", "error"}, None),
    "nice": ("n", {"adjustment"}, None),
    "ionice": ("cnpPu", {"class", "classdata", "pid", "pgid", "uid"}, None),
    "exec": ("a", set(), None),
    "time": ("fo", {"format", "output"}, None),
    "caffeinate": ("tw", set(), None),
}
_CHDIR = {("env", "C"), ("env", "chdir"), ("sudo", "D"), ("sudo", "chdir")}
_SPLIT = {("env", "S"), ("env", "split-string")}

ASSIGNMENT_WORD = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(?:\[[^\]]*\])?\+?=")
_BRACE = re.compile(r"\{[^{}]*(?:,|\.\.)[^{}]*\}")
_HEREDOC = ("<<", "<<-")
_REDIRECT_OPS = ("&>>", "&>", "<<<", "<<-", "<<", "<>", "<&", ">>", ">|", ">&", "<", ">")
_ANSI_SIMPLE = {"a": "\x07", "b": "\b", "e": "\x1b", "E": "\x1b", "f": "\f", "n": "\n",
                "r": "\r", "t": "\t", "v": "\v", "\\": "\\", "'": "'", '"': '"', "?": "?"}
_SHELL_C = re.compile(r"^-[A-Za-z]*c[A-Za-z]*$")
UNTERMINATED = "unterminated"   # the start of each open-quote reason


def ansi_c(body: str) -> str:
    """The text of the body of an ANSI-C $'...' string (bash QUOTING)."""
    out, i, n = [], 0, len(body)
    while i < n:
        c = body[i]
        if c != "\\" or i + 1 >= n:
            out.append(c)
            i += 1
            continue
        d = body[i + 1]
        i += 2
        if d in _ANSI_SIMPLE:
            out.append(_ANSI_SIMPLE[d])
        elif d in "01234567":
            m = re.match(r"[0-7]{1,3}", body[i - 1:])
            out.append(chr(int(m.group(0), 8) & 0xff))
            i += len(m.group(0)) - 1
        elif d == "x" and re.match(r"[0-9A-Fa-f]", body[i:i + 1]):
            m = re.match(r"[0-9A-Fa-f]{1,2}", body[i:])
            out.append(chr(int(m.group(0), 16)))
            i += len(m.group(0))
        elif d in "uU" and re.match(r"[0-9A-Fa-f]", body[i:i + 1]):
            m = re.match(r"[0-9A-Fa-f]{1,%d}" % (4 if d == "u" else 8), body[i:])
            code = int(m.group(0), 16)
            out.append(chr(code) if code <= 0x10FFFF else "?")
            i += len(m.group(0))
        elif d == "c" and i < n:
            out.append(chr(ord(body[i]) & 0x1F))
            i += 1
        else:
            out.append("\\" + d)
        text = "".join(out)
        if "\0" in text:                     # bash ends the string at a NUL byte
            return text[:text.index("\0")]
    return "".join(out)


_ENV_ESCAPES = {"f": "\f", "n": "\n", "r": "\r", "t": "\t", "v": "\v", "#": "#", "$": "$",
                '"': '"', "'": "'", "\\": "\\"}


def env_split(text: str):
    """The arguments of an env -S string, split as GNU env does (env-invocation: spaces and
    tabs separate, '...' is literal except \\' and \\\\, "..." keeps escapes, \\_ is a separator
    outside quotes and a space inside, \\c ends the string, # at the start of an argument ends
    it). None when env rejects the string or devkit cannot read it (an unknown escape, an open
    quote, $ or ${VAR})."""
    args, cur, quote, i, n = [], None, "", 0, len(text)

    def end():
        nonlocal cur
        if cur is not None:
            args.append(cur)
        cur = None

    while i < n:
        c = text[i]
        if quote == "'":
            if c == "'":
                quote = ""
            elif c == "\\" and text[i + 1:i + 2] in ("\\", "'"):
                cur += text[i + 1]
                i += 1
            else:
                cur += c
            i += 1
            continue
        if c == "\\":
            d = text[i + 1:i + 2]
            if d == "c" and not quote:
                break
            if d == "_":
                if quote:
                    cur += " "
                else:
                    end()
            elif d in _ENV_ESCAPES and d:
                cur = (cur or "") + _ENV_ESCAPES[d]
            else:
                return None
            i += 2
            continue
        if c == "$":
            return None
        if quote == '"':
            if c == '"':
                quote = ""
            else:
                cur += c
        elif c in " \t\n\r\v\f":
            end()
        elif c in "'\"":
            quote = c
            cur = cur or ""
        elif c == "#" and cur is None:
            break
        else:
            cur = (cur or "") + c
        i += 1
    if quote:
        return None
    end()
    return args


def join_continuations(text: str) -> str:
    """Remove each backslash-newline pair outside single quotes, as bash does before it splits
    words (Escape-Character, Double-Quotes in the bash manual)."""
    out, i, quote = [], 0, ""
    while i < len(text):
        c = text[i]
        if quote == "'":
            quote = "" if c == "'" else quote
        elif c == "\\":
            if text[i + 1:i + 2] == "\n":
                i += 2
                continue
            out.append(text[i:i + 2])
            i += 2
            continue
        elif c == '"':
            quote = "" if quote == '"' else '"'
        elif c == "'" and not quote:
            quote = "'"
        out.append(c)
        i += 1
    return "".join(out)


class Word:
    __slots__ = ("val", "bare", "dynamic", "glob", "brace", "quoted", "start", "raw")

    def __init__(self, start=0, val=""):
        self.val, self.bare, self.raw = val, val, val
        self.dynamic = self.glob = self.brace = self.quoted = False
        self.start = start


class Command:
    __slots__ = ("words", "assigns", "chdir", "scope", "primary", "xargs", "redirects", "level")

    def __init__(self, words, assigns, chdir, scope, primary, xargs, redirects, level):
        self.words, self.assigns, self.chdir = words, assigns, chdir
        self.scope, self.primary, self.xargs = scope, primary, xargs
        self.redirects, self.level = redirects, level

    @property
    def argv(self):
        return [w.val for w in self.words]

    @property
    def dynamic(self):
        return [w.dynamic for w in self.words]

    def __repr__(self):
        return "Command(%r%s)" % (self.argv, "" if self.primary else ", extra")


class Analysis:
    def __init__(self):
        self.commands = []
        self.unresolved = []
        self.counter = 0

    def new_scope(self, scope):
        self.counter += 1
        return scope + (self.counter,)

    def reason(self, why):
        if why not in self.unresolved:
            self.unresolved.append(why)


def _too_deep():
    return "the command nests sh -c, eval, env -S or substitutions deeper than %d levels" % MAX_NESTING


class _Raw:
    __slots__ = ("words", "scope", "redirects", "level", "chdir")


class _Tokenizer:
    """Tokenize one text as bash reads it (a port of tokenizeShell in adapters/opencode/
    devkit.js); each simple command is resolved into Commands as it ends."""

    def __init__(self, src, an, chdir=()):
        self.src, self.n, self.i, self.an = src, len(src), 0, an
        self.heredocs = []
        self.chdir = list(chdir)

    # ---- nested parts ----------------------------------------------------------------
    def nested(self, opener, scope, level):
        """self.i is after an opener; read the list up to its ")" and step past it."""
        if level >= MAX_NESTING:
            self.an.reason(_too_deep())
            depth = 1
            while self.i < self.n and depth:
                c = self.src[self.i]
                depth += (c == "(") - (c == ")")
                self.i += 1
            return
        if self.parse_list(")", self.an.new_scope(scope), level + 1):
            self.i += 1
        else:
            self.an.reason("unbalanced %s" % opener)

    def arithmetic(self, start):
        """self.i is at the first "(" of "((" (start: the index after the "(("). Skip to the
        matching "))"; a command inside is unresolved."""
        depth = 0
        while self.i < self.n:
            c = self.src[self.i]
            if c == "(":
                depth += 1
            elif c == ")":
                depth -= 1
                if depth == 0:
                    break
            self.i += 1
        body = self.src[start:self.i]
        self.i += 1
        if "$(" in body or "`" in body or "<(" in body or ">(" in body:
            self.an.reason("a command inside arithmetic")

    def backtick(self, scope, level):
        j, inner = self.i + 1, []
        while j < self.n and self.src[j] != "`":
            if self.src[j] == "\\" and j + 1 < self.n and self.src[j + 1] in "`\\$":
                j += 1
            inner.append(self.src[j])
            j += 1
        if j >= self.n:
            self.an.reason("unbalanced backticks")
            self.i = self.n
        else:
            self.i = j + 1
        if level >= MAX_NESTING:
            self.an.reason(_too_deep())
            return
        sub = _Tokenizer("".join(inner), self.an, self.chdir)
        sub.parse_list(None, self.an.new_scope(scope), level + 1)

    def brace(self):
        """${...} at self.i; step past it."""
        start, depth = self.i, 0
        while self.i < self.n:
            c = self.src[self.i]
            if c == "\\":
                self.i += 1
            elif c == "{":
                depth += 1
            elif c == "}":
                depth -= 1
                if depth == 0:
                    break
            self.i += 1
        if self.i >= self.n:
            self.an.reason("unbalanced ${")
        if re.search(r"\$\(|`|<\(|>\(", self.src[start:self.i]):
            self.an.reason("a command inside ${...}")
        self.i += 1

    def read_heredocs(self, scope, level):
        """Read the bodies of the here-documents of the line that just ended."""
        while self.heredocs:
            delim, strip, quoted = self.heredocs.pop(0)
            lines = []
            while self.i < self.n:
                j = self.src.find("\n", self.i)
                end = self.n if j < 0 else j
                line = self.src[self.i:end]
                self.i = self.n if j < 0 else j + 1
                if (line.lstrip("\t") if strip else line) == delim:
                    break
                lines.append(line)
            if not quoted:
                body = _Tokenizer("\n".join(lines), self.an, self.chdir)
                body.scan_expansions(scope, level)

    def scan_expansions(self, scope, level):
        """Run the substitutions of a text that the shell expands like "..." (an unquoted
        here-document body)."""
        while self.i < self.n:
            c, nxt = self.src[self.i], self.src[self.i + 1:self.i + 2]
            if c == "\\":
                self.i += 2
            elif c == "$" and nxt == "(" and self.src[self.i + 2:self.i + 3] == "(":
                self.i += 1
                self.arithmetic(self.i + 2)
            elif c == "$" and nxt == "(":
                self.i += 2
                self.nested("$(", scope, level)
            elif c == "$" and nxt == "{":
                self.brace()
            elif c == "`":
                self.backtick(scope, level)
            else:
                self.i += 1

    # ---- one list of commands ----------------------------------------------------------
    def parse_list(self, close, scope, level):
        src, n = self.src, self.n
        st = {"words": [], "redirects": [], "word": None, "redirect": None}

        def fresh():
            return Word(start=self.i)

        def end_word():
            word = st["word"]
            if word is None:
                return
            word.raw = src[word.start:self.i]
            word.brace = bool(_BRACE.search(word.bare))
            if st["redirect"]:
                op = st["redirect"]
                st["redirects"].append((op, word.val))
                if op in _HEREDOC:
                    self.heredocs.append((word.val, op == "<<-", word.quoted))
                st["redirect"] = None
            else:
                st["words"].append(word)
            st["word"] = None

        def end_command():
            end_word()
            if st["redirect"] in _HEREDOC:
                self.an.reason("a here-document without a delimiter")
            if st["words"]:
                raw = _Raw()
                raw.words, raw.scope, raw.redirects = st["words"], scope, st["redirects"]
                raw.level, raw.chdir = level, self.chdir
                _resolve(self.an, raw)
            st["words"], st["redirects"], st["redirect"] = [], [], None

        def lit(text, quoted):
            if st["word"] is None:
                st["word"] = fresh()
            w = st["word"]
            w.val += text
            w.bare += "_" * len(text) if quoted else text
            if quoted:
                w.quoted = True

        def dyn(start):
            if st["word"] is None:
                st["word"] = Word(start=start)
            w = st["word"]
            w.dynamic = True
            w.val += src[start:self.i]
            w.bare += "_"

        def dollar(in_quotes):
            start, nxt = self.i, src[self.i + 1:self.i + 2]
            if nxt == "(" and src[self.i + 2:self.i + 3] == "(":
                self.i += 1
                self.arithmetic(self.i + 2)
                dyn(start)
            elif nxt == "(":
                self.i += 2
                self.nested("$(", scope, level)
                dyn(start)
            elif nxt == "[":
                end = src.find("]", self.i)
                body = src[self.i:end] if end >= 0 else src[self.i:]
                if "$(" in body or "`" in body:
                    self.an.reason("a command inside arithmetic")
                self.i = n if end < 0 else end + 1
                dyn(start)
            elif nxt == "{":
                self.brace()
                dyn(start)
            elif nxt and re.match(r"[A-Za-z_]", nxt):
                self.i += 2
                while self.i < n and re.match(r"\w", src[self.i]):
                    self.i += 1
                dyn(start)
            elif nxt and nxt in "0123456789@*#?$!-":
                self.i += 2
                dyn(start)
            elif not in_quotes and nxt == "'":
                j = self.i + 2
                while j < n and src[j] != "'":
                    j += 2 if src[j] == "\\" else 1
                if j >= n:
                    self.an.reason("unterminated $'")
                    self.i = n
                    return
                lit(ansi_c(src[self.i + 2:j]), True)
                self.i = j + 1
            elif not in_quotes and nxt == '"':
                self.i += 1                   # $"..." reads as "..."
            else:
                lit("$", in_quotes)
                self.i += 1

        while self.i < n:
            c = src[self.i]
            nxt = src[self.i + 1:self.i + 2]
            if c == "\\":
                if nxt == "\n":
                    self.i += 2
                elif nxt == "\r" and src[self.i + 2:self.i + 3] == "\n":
                    self.i += 3
                else:
                    lit(nxt if nxt else "\\", True)
                    self.i += 2
            elif c == "'":
                end = src.find("'", self.i + 1)
                if end < 0:
                    self.an.reason("unterminated '")
                    self.i = n
                else:
                    lit(src[self.i + 1:end], True)
                    self.i = end + 1
            elif c == '"':
                if st["word"] is None:
                    st["word"] = fresh()
                st["word"].quoted = True
                self.i += 1
                while True:
                    if self.i >= n:
                        self.an.reason('unterminated "')
                        break
                    d = src[self.i]
                    if d == '"':
                        self.i += 1
                        break
                    if d == "\\" and self.i + 1 < n and src[self.i + 1] in '$`"\\\n':
                        if src[self.i + 1] != "\n":
                            lit(src[self.i + 1], True)
                        self.i += 2
                    elif d == "$":
                        dollar(True)
                    elif d == "`":
                        start = self.i
                        self.backtick(scope, level)
                        dyn(start)
                    else:
                        lit(d, True)
                        self.i += 1
            elif c == "$":
                dollar(False)
            elif c == "`":
                start = self.i
                self.backtick(scope, level)
                dyn(start)
            elif c in " \t\r":
                end_word()
                self.i += 1
            elif c == "#" and st["word"] is None:
                while self.i < n and src[self.i] != "\n":
                    self.i += 1
            elif c in "<>" and nxt == "(":
                start = self.i
                self.i += 2
                self.nested(c + "(", scope, level)
                dyn(start)
            elif c in "<>" or (c == "&" and nxt == ">"):
                w = st["word"]
                if w is not None and not w.quoted and not w.dynamic and \
                        re.fullmatch(r"\d+", src[w.start:self.i]):
                    st["word"] = None         # the file descriptor of 2>file
                else:
                    end_word()
                op = next(o for o in _REDIRECT_OPS if src.startswith(o, self.i))
                self.i += len(op)
                st["redirect"] = op
            elif c in ";&|\n":
                end_command()
                self.i += 1
                if c == "\n" and self.heredocs:
                    self.read_heredocs(scope, level)
            elif c == "(" and nxt == "(" and st["word"] is None and not st["words"]:
                self.arithmetic(self.i + 2)   # (( ... )): an arithmetic command
            elif c == "(":
                if st["word"] is not None:
                    self.an.reason("( inside a word")
                end_command()
                self.i += 1
                self.nested("(", scope, level)
            elif c == ")":
                if close == ")":
                    end_command()
                    return True
                self.an.reason("unbalanced parentheses")
                end_command()
                self.i += 1
            elif st["word"] is None and c in "{}" and (not nxt or nxt in " \t\n;&|"):
                end_command()                 # the group words { and }
                self.i += 1
            elif c in "*?":
                lit(c, False)
                st["word"].glob = True
                self.i += 1
            elif c == "[":
                end = src.find("]", self.i + 2)
                body = src[self.i:end + 1] if end >= 0 else ""
                if end > 0 and not re.search(r"[\s;&|<>()'\"`$\\]", body):
                    if st["word"] is None:
                        st["word"] = fresh()
                    w = st["word"]
                    w.val += body
                    w.bare += body
                    w.glob = True
                    self.i = end + 1
                else:
                    lit("[", False)
                    self.i += 1
            else:
                lit(c, False)
                self.i += 1
        end_command()
        return close is None


# ---- simple commands: precommands, env -S, sh -c and eval ------------------------------

def _precommand(word):
    if word.dynamic:
        return None
    name = word.val.rsplit("/", 1)[-1] if "/" in word.val else word.val
    return name if name in PRECOMMANDS else None


def _long_name(pre, name):
    spec = _OPTIONS.get(pre)
    if not spec:
        return name
    longs = spec[2] or spec[1]
    if name in longs or spec[2] is None:
        return name
    found = [o for o in longs if o.startswith(name)]
    return found[0] if len(found) == 1 else name


def _forms(an, raw, words, level, chdir, assigns):
    """[(words, chdir, assigns, primary, xargs)] of one tokenized simple command (a port of
    commandForms in adapters/opencode/devkit.js, with the value options of the wrappers)."""
    k, first_pre, xargs = 0, -1, False
    chdir, assigns = list(chdir), list(assigns)
    while True:
        while k < len(words) and ASSIGNMENT_WORD.match(words[k].raw):
            assigns.append(words[k].val)
            k += 1
        if k >= len(words) or words[k].dynamic:
            break
        w = words[k]
        if not w.quoted and w.val in KEYWORDS:
            k += 1
            continue
        pre = _precommand(w)
        if not pre:
            break
        if first_pre < 0:
            first_pre = k
        xargs = xargs or pre == "xargs"
        pre_at = k
        k += 1
        short_v, long_v, _ = _OPTIONS.get(pre, ("", set(), None))
        duration = pre == "timeout"
        while k < len(words):
            o = words[k]
            v = o.val
            if v == "--":
                k += 1
                break
            if not v.startswith("-") or (v == "-" and pre != "env") or pre in ("!", "-"):
                if duration and not o.dynamic:
                    duration = False          # timeout DURATION
                    k += 1
                    continue
                break
            if v == "-":
                k += 1
                continue
            opt, value, vword = None, None, None
            if v.startswith("--"):
                name, eq, val = v[2:].partition("=")
                name = _long_name(pre, name)
                if name in long_v:
                    opt = name
                    if eq:
                        value, vword = val, o
                    elif k + 1 < len(words):
                        k += 1
                        value, vword = words[k].val, words[k]
            else:
                letters = v[1:]
                for idx, ch in enumerate(letters):
                    if ch in short_v:
                        opt = ch
                        if letters[idx + 1:]:
                            value, vword = letters[idx + 1:], o
                        elif k + 1 < len(words):
                            k += 1
                            value, vword = words[k].val, words[k]
                        break
            k += 1
            if opt is None:
                continue
            if (pre, opt) in _CHDIR:
                chdir.append(None if vword is None or vword.dynamic else value)
            elif (pre, opt) in _SPLIT:
                if vword is None:
                    return []                 # env -S without a string fails
                split = None if vword.dynamic else env_split(value)
                if split is None:
                    an.reason("env -S with a string that devkit cannot split")
                    continue
                if level >= MAX_NESTING:
                    an.reason(_too_deep())
                    continue
                # The split words take the place of the option: env reads them as its own
                # arguments (more options, VAR=value, then the command), then the rest.
                nested = [words[pre_at]] + [Word(val=s) for s in split] + words[k:]
                return _forms(an, raw, nested, level + 1, chdir, assigns)
    forms = []
    if words[k:]:
        forms.append((words[k:], chdir, assigns, True, xargs))
    if first_pre >= 0:
        for j in range(first_pre + 1, len(words)):
            if j != k:
                forms.append((words[j:], chdir, assigns, False, xargs))
            # A precommand inside the guessed words (an unknown option took no value).
            if j > k and level < MAX_NESTING and _precommand(words[j]):
                forms += [(f[0], f[1], f[2], False, f[4])
                          for f in _forms(an, raw, words[j:], level + 1, chdir, assigns)]
    return [f for f in forms if f[0]]


def _resolve(an, raw):
    seen = set()
    for words, chdir, assigns, primary, xargs in _forms(an, raw, raw.words, raw.level,
                                                        raw.chdir, []):
        cmd = Command(words, assigns, chdir, raw.scope, primary, xargs, raw.redirects, raw.level)
        an.commands.append(cmd)
        head = words[0]
        if primary and not head.dynamic and not head.quoted and head.val in UNMODELLED_HEADS:
            an.reason("%s is not analyzed" % head.val)
        if id(head) in seen or head.dynamic:
            continue
        seen.add(id(head))
        name = os.path.basename(head.val)
        body = None
        if name in SHELLS:
            idx, saw_c = 1, False
            while idx < len(words):
                v = words[idx].val
                if v == "--":
                    idx += 1
                    break
                if v[:1] in ("-", "+") and len(v) > 1:
                    saw_c = saw_c or bool(_SHELL_C.match(v))
                    idx += 2 if v in ("-o", "+o", "-O", "+O") else 1
                    continue
                break
            if not saw_c and primary and (idx >= len(words) or any(
                    words[i].val in ("-s", "-i") for i in range(1, idx))):
                an.reason("%s reads its commands from stdin" % name)
            if saw_c and idx < len(words):
                if words[idx].dynamic:
                    an.reason("%s -c with a command built at run time" % name)
                else:
                    body = words[idx].val
        elif name == "eval" and len(words) > 1:
            if any(w.dynamic for w in words[1:]):
                an.reason("eval of a command built at run time")
            else:
                body = " ".join(w.val for w in words[1:])
        if body is None:
            continue
        if raw.level >= MAX_NESTING:
            an.reason(_too_deep())
            continue
        sub = _Tokenizer(body, an, chdir)
        sub.parse_list(None, an.new_scope(raw.scope), raw.level + 1)


def analyze(text) -> Analysis:
    """The Analysis of a shell command line (see the module docstring)."""
    an = Analysis()
    _Tokenizer(str(text or ""), an).parse_list(None, (), 0)
    return an


def command_word_reason(cmd) -> str:
    """Why devkit cannot see the program of a command, or ""."""
    head = cmd.words[0]
    if head.dynamic:
        return "the command name is built at run time"
    if head.glob:
        return "a glob in the command word"
    if head.brace:
        return "brace expansion in the command word"
    return ""


def opaque(analysis) -> str:
    """The first reason why devkit cannot see every program of the analyzed text, or ""."""
    if analysis.unresolved:
        return analysis.unresolved[0]
    for cmd in analysis.commands:
        if cmd.primary:
            why = command_word_reason(cmd)
            if why:
                return why
    return ""
