# Open issues in the order of work, in groups. Input: gh issue list --state open
#   --json number,title,url,labels,parent,blockedBy,subIssues
# Order: priority, then the position in the sub-issue list of the parent. A waiting parent holds its tasks.
(map({key: .url, value: .}) | from_entries) as $all
| def names: [.labels[].name];
  def has($label): any(names[]; . == $label);
  def up: if .parent then $all[.parent.url] // empty else empty end;
  def line: ., (up | line);
  def prio: first(line | names[] | select(startswith("priority:p"))) // "priority:p1";
  def path: . as $i | [up] | if length == 0 then [$i.number]
      else (.[0] | path) + [(.[0].subIssues.nodes | map(.url) | index($i.url)) // $i.number] end;
  def group:
    if (.subIssues.nodes | length) > 0 then
      (.url as $u | if any($all[]; .parent.url? == $u) then ""
        elif has("in-review") then "In review" else "All sub-issues closed" end)
    elif has("in-progress") then "In progress"
    elif has("in-review") then "In review"
    elif any(line; has("needs-me")) then "Needs the user"
    elif any(line; has("priority:p2")) then "Later"
    elif any(line; .blockedBy.nodes[] | .state == "OPEN") then "Blocked"
    else "Next" end;
  map({g: group, p: prio, o: path, number, title, parent}) as $rows
| ("Next", "In progress", "In review", "Needs the user", "Blocked", "Later", "All sub-issues closed") as $g
| ($rows | map(select(.g == $g)) | sort_by(.p, .o)) as $list
| select($list | length > 0)
| "\($g):", ($list[] | "#\(.number) \(.title) [\(.p)]" + (if .parent then " in #\(.parent.number) \(.parent.title)" else "" end))
