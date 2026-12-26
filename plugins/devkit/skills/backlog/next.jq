# Open issues in the order of work, in groups. Input: gh issue list --state open
#   --json number,title,url,labels,parent,blockedBy,subIssues
# Order: p0, then the tasks of a parent in progress, then priority, then the code of the parent (E2: ...), then the position in its sub-issue list.
# A waiting parent holds its tasks. "Fix the order": titles, lists and "blocked by" do not agree.
(map({key: .url, value: .}) | from_entries) as $all
| def names: [.labels[].name];
  def has($label): any(names[]; . == $label);
  def up: if .parent then $all[.parent.url] // empty else empty end;
  def line: ., (up | line);
  def prio: first(line | names[] | select(startswith("priority:p"))) // "priority:p1";
  def code: .title | (capture("^(?<c>[A-Z]+[0-9]+(\\.[0-9A-Za-z]+)*):").c // null);
  def key: code | if . then split(".") | map([scan("[0-9]+|[A-Za-z]+") | tonumber? // .]) else null end;
  def family: if length == 1 then .[0][:1] else .[:-1] end;               # E2.3b: the tasks of E2
  def step: if length == 1 then .[0][1:] else .[-1][:1] end;              # E2.3b: 3 (a and b run in parallel)
  def waits: [.blockedBy.nodes[] | select(.state == "OPEN")];
  def path: . as $i | [up] | if length == 0 then [$i | if key then [0, key] else [1, .number] end]
      else (.[0] | path) + [(.[0].subIssues.nodes | map(.url) | index($i.url)) // $i.number] end;
  def chain: [waits[].url] | until(. as $s | [$all[$s[]] // empty | waits[].url] - $s == [];
      . as $s | . + [$all[$s[]] // empty | waits[].url] | unique);
  def early:  # an open task of the same parent with an earlier number does not block this one
    key as $k | (code // "" | test("^E[0-9]+\\.")) and (chain as $c | all($c[]; $all[.])  # else: unknown, another repository
      and any($all[]; .url as $u | key | . and length > 1 and family == ($k | family) and step < ($k | step)
        and ($c | index($u) | not)));
  def ref: if $all[.url] then "#\(.number)" else (.url | capture("github.com/(?<r>.+)/issues/").r) + "#\(.number)" end;
  def group:
    if (.url as $u | any($all[]; .parent.url? == $u)) then ""
    elif has("needs-me") then "Needs the user"
    elif has("in-review") then "In review"
    elif has("in-progress") and ((.subIssues.nodes | length) == 0 or (waits | length) == 0) then "In progress"
    elif any(line; has("needs-me")) then "Needs the user"
    elif (any(line; has("in-progress")) | not) and any(line; prio | test("p[01]$") | not) then "Later"
    elif any(line; waits | length > 0) then "Blocked"
    elif (.subIssues.nodes | length) > 0 then "All sub-issues closed"
    elif early then ""
    else "Next" end;
  def wrong:
    key as $k | code as $c
    | if $k and ((.parent or (.subIssues.nodes | length) > 0) or ($c | startswith("E"))) and ([$all[] | select(code == $c)] | length) > 1 then "two issues have this number"
      elif $k and any(waits[] | select($all[.url]); key | . and family == ($k | family) and step >= ($k | step)) then "its blocker does not have an earlier number"
      elif early then "an earlier number is open, but does not block this one"
      elif [.subIssues.nodes[] | select(.state == "OPEN") | key | select(.)] | . != sort then "the sub-issue list has another order"
      else empty end;
  map({g: group, p: prio, s: ([up | line | has("in-progress")] | any | not), o: path, number, title, parent, w: ([line | waits[] | ref] | unique | join(", "))}) as $rows
| ([.[] | (wrong as $why | "#\(.number) \(.title) - \($why)")] | select(length > 0) | "Fix the order:", .[]),
  (("In progress", "Next", "Needs the user", "Blocked", "In review", "Later", "All sub-issues closed") as $g
| ($rows | map(select(.g == $g)) | sort_by(.p != "priority:p0", .s, .p, .o)) as $list
| select($list | length > 0)
| "\($g):", ($list[] | "#\(.number) \(.title) [\(.p)]" + (if .parent then " in #\(.parent.number) \(.parent.title)" else "" end)
    + (if $g == "Blocked" then " - waits for \(.w)" else "" end)))
