# Open issues in the order of work, in groups. Input: gh issue list --state open
#   --json number,title,url,labels,parent,blockedBy,subIssues
# Order: priority, then a parent in progress, then the code of the parent (E2: ...), then the position in its sub-issue list.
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
  def group:
    if (.subIssues.nodes | length) > 0 then
      (.url as $u | if any($all[]; .parent.url? == $u) then ""
        elif has("in-review") then "In review" else "All sub-issues closed" end)
    elif has("in-progress") then "In progress"
    elif has("in-review") then "In review"
    elif any(line; has("needs-me")) then "Needs the user"
    elif any(line; prio | test("p[01]$") | not) then "Later"
    elif any(line; waits | length > 0) then "Blocked"
    else "Next" end;
  def wrong:
    key as $k | code as $c
    | if $k and ([$all[] | select(code == $c)] | length) > 1 then "two issues have this number"
      elif $k and any(waits[]; key | . and family == ($k | family) and step >= ($k | step)) then "its blocker does not have an earlier number"
      elif [.subIssues.nodes[] | select(.state == "OPEN") | key | select(.)] | . != sort then "the sub-issue list has another order"
      else empty end;
  map({g: group, p: prio, s: ([up | line | has("in-progress")] | any | not), o: path, number, title, parent, w: ([line | waits[] | "#\(.number)"] | unique | join(", "))}) as $rows
| ([.[] | (wrong as $why | "#\(.number) \(.title) - \($why)")] | select(length > 0) | "Fix the order:", .[]),
  (("Next", "In progress", "In review", "Needs the user", "Blocked", "Later", "All sub-issues closed") as $g
| ($rows | map(select(.g == $g)) | sort_by(.p, .s, .o)) as $list
| select($list | length > 0)
| "\($g):", ($list[] | "#\(.number) \(.title) [\(.p)]" + (if .parent then " in #\(.parent.number) \(.parent.title)" else "" end)
    + (if $g == "Blocked" then " - waits for \(.w)" else "" end)))
