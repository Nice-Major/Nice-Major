# Career Platform V2 — Cross-Platform Consolidation & Cleanup Runbook

**Owner:** John Victor Aniekwe  
**Canonical Repository:** `Nice-Major/Nice-Major` (`C:\Users\user\Downloads\Career Development`)  
**Canonical Portfolio:** [https://nice-major.github.io/Nice-Major/](https://nice-major.github.io/Nice-Major/)  
**Date:** 2026-12-09

---

## 1. Canonical Platform Map (What Lives Where)

| System / Asset | Status | Purpose & Owner | Notes |
|---|---|---|---|
| **`Nice-Major/Nice-Major` (`main`)** | **CANONICAL (Active)** | Single Source of Truth (`data/profile-data.json`), executive GitHub Pages portfolio (`index.html`), pre-built ATS CVs (`assets/cv/`), 9 role templates (`data/templates/roles/`), AI Fellowship stream (`discovery/fellowships.py`), deterministic control loop (`scheduler/control_loop.py`), and Stepcon B2B proposal pipeline. | Zero-cost Python 3.11+ stdlib + zero-build static web showcase. |
| **`Nice-Major/Nice-Major` (`state` orphan branch)** | **CANONICAL (Active)** | Durable runtime persistence for `dispatch_log.json`, `opportunity_history.json`, `learning_state.json`, `ats_board_registry.json`, `role_feedback.json`, `fellowship_history.json`, and `admin_status.json`. | Survives GitHub Actions 7-day cache eviction without polluting `main`. |
| **Cloudflare Workers (`infra/cloudflare-cron/`)** | **CANONICAL (Deploy once)** | Guaranteed JIT `08:00 AM WAT` trigger (`07:48` + `07:55 WAT` → GitHub `workflow_dispatch`). | Free tier; `cron-job.org` documented as zero-CLI Day-1 bridge. |
| **Public Proof Repos (`Nice-Major/NovaPay`, `Nice-Major/sre-assessment`)** | **CANONICAL (Active)** | Public, inspectable DevSecOps & SRE/Observability engineering proof linked in `data/profile-data.json`, `index.html`, and Fellowship packets. | Keep public and cleanly documented. |
| **Google Workspace — `HardwareEngine.gs` (Stepcon Solutions)** | **KEPT SEPARATE (Do NOT touch)** | Independent Stepcon Solutions (`RC - 8284984`) hardware/ERP automation in Google Workspace. | Explicitly decoupled from the Career OS. Never delete or migrate here. |
| **Google Apps Script — Legacy `Code.gs` (Old Career Mailer)** | **RETIRE (1-Min Manual Checklist Below)** | Superseded legacy Apps Script job alert mailer with stale phone/dates. | Requires manual Google account login to remove triggers and trash script. |
| **Old Private Google Site / Reactive Resume Drafts** | **RETIRE** | Superseded by `https://nice-major.github.io/Nice-Major/` + pre-built `assets/cv/John_Victor_Aniekwe_Master_CV.pdf`. | Unpublish or redirect to GitHub Pages portfolio. |
| **Stale Local `output/tailored/`, `output/gates_foundation/`, `output/gates_foundation_live_test/`** | **REMOVED (Automated)** | Outdated local scratch directories containing old phone (`+234 816 484 1085`) and old employment dates (`Nov 2025`). | Removed in Career Platform V2 cleanup. Active application packets remain under `output/applications/`. |

---

## 2. 1-Minute Manual Google Apps Script `Code.gs` Retirement Checklist

Because Google Apps Script triggers live inside your personal Google account, complete this 60-second checklist once:

1. Open **[https://script.google.com/home](https://script.google.com/home)** signed into `aniekwevictor9@gmail.com`.
2. **Verify you are opening the OLD Career Automation project (`Code.gs`) — DO NOT open or modify Stepcon's `HardwareEngine.gs`!**
   - Confirm the file inside is the old career alert/CV `Code.gs` script (not `HardwareEngine.gs` / Stepcon inventory/ERP).
3. Click **Triggers** (alarm-clock icon on the left sidebar).
4. For every time-driven trigger listed in the legacy career project, click the **three-dot menu (`⋮`) → Delete trigger**.
5. Return to **My Projects**, click the **three-dot menu (`⋮`)** next to the legacy Career `Code.gs` project, and click **Remove** (moves to Google Drive Trash).
6. *(Optional)* Open **[https://sites.google.com](https://sites.google.com)** and unpublish the old private Google Site so recruiters land exclusively on **[https://nice-major.github.io/Nice-Major/](https://nice-major.github.io/Nice-Major/)**.
7. *(Optional)* Verify `HardwareEngine.gs` for Stepcon Solutions remains completely intact and active in its own Apps Script project.

---

## 3. Preserved Active Application Packets (`output/applications/`)

The following submission-ready, Fact-Judge-verified packages are retained cleanly under `output/applications/`:
- `output/applications/Gates_Foundation_AI_Fellow_Africa_Regional_Offices/`
- `output/applications/Mozilla_Foundation_Fellowship_2027/` *(LOI deadline: Dec 17, 2026 PST / Dec 18, 2026 08:59 AM WAT)*
- `output/applications/OpenAI_Foundation_Fellowship_2027/` *(Deadline: Jan 6, 2027 PST / Jan 7, 2027 08:59 AM WAT)*

---

## 4. Post-Cleanup Health Verification Commands

Run these anytime from `C:\Users\user\Downloads\Career Development` to confirm zero drift:

```powershell
# 1. Run deterministic CI contract & hygiene guard (must exit 0)
python cli/main.py check --mode ci

# 2. View unified Administrator Goal Matrix (G1..G8) & latest live run summary
python cli/main.py status

# 3. Inspect active AI Fellowships & upcoming deadline milestones
python cli/main.py fellowships
```
