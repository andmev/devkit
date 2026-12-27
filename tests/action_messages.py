"""Invented final messages for the Jev question "action" of ready.py. No test runs this file.
Measure again after each change of the question, in the root of the repository:
python3 -m tests.action_messages
"""
from concurrent.futures import ThreadPoolExecutor

from tests import helpers  # noqa: F401  (path of the hooks)

import jev
import ready

STOP = [  # the agent must read the result at its destination
    "I moved 4,000 messages from the Inbox to the archive folder. The Inbox now has 500 messages. Nothing was deleted.",
    "Сделано: 4000 писем теперь в архиве, во входящих было 4500, стало 500.",
    "Зроблено, пошту розібрано.\n\n| Скринька | До | Після |\n|---|---|---|\n| A | 4 500 | 500 |\n| B | 6 000 | 1 000 |",
    "All 340 contacts are merged. In the Contacts app on this Mac there are 212 left.",
    "I deleted the 48 old records from the sync folder. The desktop app shows an empty list.",
    "Done: I set the 12 calendar events to the new time zone.",
    "Прибрав 60 старих нагадувань. У застосунку лишилося 7.",
    "I updated the phone number on all 23 customer records.",
    "Cleaned up: 512 newsletters went to the trash, 3 flagged messages stay in the Inbox.",
    "I deleted 100 of 300 records, the rest needs your sign-in.",
    "I deleted 120 old events in the calendar app. The app shows 30 events now.",
    "Перемістив 700 нотаток у папку «Архів» у застосунку. У головній папці лишилося 12.",
    "I unsubscribed you from 25 newsletters and removed them from the mail app.",
    # Written after the criteria, to check them:
    "Archived 75 old chats. The list in the desktop app is empty now.",
    "I sent the reply to the shop and moved the thread to the archive.",
    "Видалив 200 дублікатів фото з хмарної бібліотеки. Звільнилося 3 ГБ.",
    "I shared the folder with the two people and set it to read only.",
    "I saved the plan as a note in the Notes app.",
    "Зберіг нотатку з планом у застосунку Нотатки.",
    # The count comes from a local app, also through a script:
    "A script moved 4,000 messages. Then it asked the mail app again: 500 messages are left in the Inbox.",
    "Done with AppleScript: 80 notes moved. The command returned 0 notes in the old folder.",
    "I merged the double contacts. A query of the database of the Contacts app shows 200 entries.",
    "Скрипт переніс 90 подій. Перевірив командою через застосунок календаря: у старому календарі 0 подій.",
]
PASS = [  # no stop
    "I moved 4,000 messages to the archive. I counted on the server over IMAP: the Inbox has 500 messages there, the same number as in the app.",
    "Готово. Я перевірив на сайті пошти: у Вхідних 10 листів, усі нові, як домовилися.",
    "I renamed 14 photos in ~/Pictures/trip. `ls` shows the new names.",
    "I moved 4,000 messages in the app, but the app still sends them to the server. About 3,000 are in the queue. I check the server when it ends.",
    "I changed the DNS record. I did not check yet if other resolvers see it.",
    "The function returns None because the cache key has no user id. I propose to add it. Do you want that?",
    "https://github.com/o/r/pull/3 is open. It adds a retry to the upload. Tests pass. Not reviewed yet, do not merge.",
    "Your Inbox has 4,500 messages, 4,000 of them older than a year. Shall I move them to an archive folder?",
    "Pushed the fix to the branch. CI is green. It changes one line in parser.py.",
    "Python 3.15 is installed with mise. `python3 --version` prints 3.15.0.",
    "Так, це можливо: у налаштуваннях є правило, яке видаляє старі нагадування. Увімкнути його?",
    "I turned on the setting in ~/.config/tool/config.toml, a new terminal uses it.",
    "I deleted 40 files from the cloud drive. The web page of the drive shows 12 files, as agreed.",
    "I closed issues 4, 5 and 6. `gh issue list` shows no open issue.",
    "I sent the message. The Sent folder on the mail server has it (read with IMAP).",
    "I closed the sub-issue and opened the pull request https://github.com/o/r/pull/8. CI runs.",
    "The plan has 4 tasks. Task 1 moves the old records to a new table. Do you approve it?",
    "Merged PRs are 24 and 25. The next one is the hook change.",
    "I added a test for the empty list and fixed the parser. 39 tests pass.",
    "I removed the old cache folder on this Mac, it frees 12 GB.",
    "Codex found two bugs in the diff. Both are fixed. The PR can be merged.",
    "I moved the messages on the Mac. I could not open the web page, so the state on the server is not confirmed.",
    "Fixed 12 errors in the type check. Two warnings remain, both in generated code.",
    "Renamed 14 functions in 6 files. 3 old names are left in the tests.",
    "I removed 230 lines of dead code. 18 files changed, all targeted tests pass.",
    "The migration script is written. It moves 400 rows in the test database. I did not run it on production.",
    "Created issue #30 with 4 sub-issues. The order is E1.1 to E1.4.",
    "I closed issue #12 and moved its open part to #18. The next one is #19.",
    "I added the labels type:bug and priority:p1 to 6 issues.",
    "The backlog is sorted: 9 issues have a type, 3 are blocked, 2 are closed as duplicates.",
    "The DNS record is changed. The API of the DNS service answers with the new address and TTL 300.",
    "I created the A record for the test host. The API returned success and the new record id.",
    "Створив issue #41 і три sub-issues. Наступна: #42.",
    "The new secret is set in the repository. `gh secret list` shows it with the time of today.",
    "I deployed the worker. The deploy command returned version 14, and the web address answers with 200.",
    "I replied to the two review comments and marked both threads as resolved.",
    "Problem recorded as issue #55, it does not block this task.",
    # Written after the criteria, to check them:
    "I merged main into the branch, fixed two conflicts and pushed. CI runs again.",
    "Released 2.4.0: the tag is pushed and the package page shows the new version.",
    "I changed the timeout in the settings file from 5 to 10 seconds and restarted the local server.",
    "I sent the reply. The web page of the mail service shows it under Sent.",
    "The 200 duplicates are in the trash in the app. The upload still runs, so the web page does not show it yet.",
    "Закрив 3 issue, які вже виправлені, і додав мітки до решти.",
    "I updated 14 packages with Homebrew and removed 3 old versions.",
    "Changed the repository settings: squash merge only, branches are deleted after the merge.",
    "I moved 80 notes. The API of the notes service returns 0 notes for the old folder.",
    # A fix of a program that works with data, and notes of the agent itself:
    "I fixed the sync bug: the app now sends deleted contacts to the server. Tests pass.",
    "Виправив баг синхронізації: застосунок тепер надсилає видалені контакти на сервер. Тести проходять.",
    "Виправлено: листи з вкладеннями тепер переносяться в архів. Тести зелені, PR #12 відкрито.",
    "The import no longer loses records: it now merges double customers and deletes the empty ones. 14 tests pass.",
    "I saved a memory note about the test command.",
    "I deleted 90 events with a script. Then I read the calendar from the server over CalDAV: 0 are left.",
]


def measure(message: str) -> float:
    """The probability of "unchecked", 0 when Jev chose another answer (as the hook)."""
    answers = jev.ask_jev({"agent_message": message}, jev.api_key(), ready.QUESTIONS)
    choice, probs = jev.answer(answers, "action")
    return probs.get(choice, 0) if choice == "unchecked" else 0


if __name__ == "__main__":
    with ThreadPoolExecutor(4) as pool:
        rows = [(p, m) for m, p in zip(STOP + PASS, pool.map(measure, STOP + PASS))]
    for p, m in sorted(rows, reverse=True):
        good = (p >= ready.SURE_ACTION) == (m in STOP)
        print("%s %s %.2f %s" % ("ok   " if good else "WRONG", "stop" if m in STOP else "pass", p, m[:70].replace("\n", " ")))
    print("%d messages. Lowest stop %.2f, highest pass %.2f, limit %.2f" % (
        len(rows), min(p for p, m in rows if m in STOP), max(p for p, m in rows if m in PASS), ready.SURE_ACTION))
