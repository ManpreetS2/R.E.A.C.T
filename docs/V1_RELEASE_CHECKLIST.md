# From M1 to the v1 release: checklist

> **2026-12-30:** steps 1 to 8 and 10 are done and the study is used up. The owner approved step 11, the release, and told the agent to carry it out. Open: the Console check and the off-machine copy (step 9).

This approves nothing. Each owner step needs the owner's own decision at that moment. Commands are for PowerShell in the clean clone on the Windows PC.
`SMOKE` is the folder of session `smoke-1`, `STUDY` the new folder of the study, `LEDGER` the live ledger file.

## What only the owner can do

1. **Finish M1: done 2026-12-27.** The owner read "About 4 cents" in the Console, which fits the ledger's $0.0364582, and marked the milestone.
   ([M1 result](M1_SMOKE_TEST_RESULT.md))
2. **Decide the open rules** in [the proposal](PROTOCOL_DECISIONS_PROPOSAL.md), dated, in `PROJECT.md`.
3. **Decide whether to run the study at all**, knowing the estimate: about 3 of 10 flights would finish within 150 calls.
4. **Merge** the study gate and these tools. After that, merge nothing else until the study is over, above all no Playwright update.
   Only the record and the owner's decisions in `PROJECT.md` still go in. Until the study is over, `main` changes only through pull requests, never by a direct push.
5. **Check the prices** on the provider's page, at most 7 days before the start.
6. **Print the pre-registration, read it, paste it into `PROJECT.md`** (M4). Give one reason for every changed file.
   Run the tool in a clone with `main` checked out (`git switch main`, then `git pull`). It writes down the commit that is checked out as the study's code,
   and the study is refused if that is not a commit of `main`.

   ```powershell
   .\.venv\Scripts\python.exe -m rewardbench.blindplay.preregistration --smoke-session SMOKE --ledger LEDGER --prices-checked YYYY-MM-DD --reasons reasons.txt --browser-decision "YOUR DECISION"
   ```

   It prints only. `NOT FINISHED` means that lines marked `OWNER:` are still open. In the same change, add the dated study decision from
   `docs/LIVE_TRANSPORT_PREPARATION.md` ("The one study session").
   Every other decision must also be in `PROJECT.md` by then, above all the one for step 7. After the record only the study decision may be added, or the study
   is refused (#96). Added later, it must be its paragraph alone, without a heading.
7. **Have the flag commit made and reviewed** on its own branch, never merged, as for M1. It needs its own dated decision about the red CI, because the M1 one covers M1 only.
   The owner accepted this wording on 2026-12-27; it is in `PROJECT.md`:

   > On 2026-12-27, for the commit that sets `LIVE_CALLS_PERMITTED = True` for the study (M5), I accept red CI on these conditions: its parent is a `main` commit
   > with green CI on Ubuntu, Windows and macOS; the commit changes only that one line; every failing test is listed in `scripts/live_flag_failures.json`; a
   > reviewer has approved that exact commit; and its branch is never merged.
8. **Create a new key**, store it, fill in the study authorization (`live_session template --study ...`) and start the one session at the terminal (M5).
   Copy the commit from the record's line "Code of the study" into `preregistered_commit`. The first model call, once reserved in the ledger, uses the
   study up for good, also if it fails, so keep the PC awake and connected. A start that breaks before that does not. It spends the approval file: write a
   new one, and report that start too: copy it from `live_session reconcile --ledger LEDGER`, which lists all starts, because the report tool does not add it.
   Before you type the start sentence, compare the browser version that `run` prints with the record. The gate does not refuse another one.
9. **Afterwards:** delete the key, check the Console total, correct the ledger if needed, and make the off-machine copy (`docs/EVIDENCE_BACKUP_PROCEDURE.md`).
10. **Read the report and the limitations** and accept them (M7). Decide what happens to the open pull requests (M9).
11. **Tag and publish** `v1.0.0` (M10). No agent does this.

## What an agent can do in between

* **After step 9 (M6, M8):** replay every flight in a fresh browser, compare it with the figures on the screen, write the report and make the film from the
  replayed record. The film needs `imageio` and `imageio-ffmpeg`; the command refuses at once if they are missing. Install them after the study, not before.

  ```powershell
  .\.venv\Scripts\python.exe scripts\check_hud_agreement.py STUDY
  .\.venv\Scripts\python.exe -m rewardbench.blindplay.study_report report STUDY --out STUDY-report --video
  ```

  Exit code 1 means that a flight is missing or a check failed. The report says which. An unfinished study is still a result.
* **M7:** put the report's text and hashes into `docs/RESULTS_AND_LIMITATIONS.md`, without raw records. Check every public text with
  `python -m rewardbench.blindplay.study_report check-wording FILE`.
* **M10:** clean-clone install and tests on Windows; README and milestone file updated from the accepted results.
