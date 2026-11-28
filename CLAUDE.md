# CLAUDE.md

Guidance for Claude Code (and humans) working in this repository.

## Project Overview

Hackathon product using a **Unitree G1** humanoid robot.
The robot recognizes a part, picks the matching label from a set of candidate labels, applies it to the part, and hands the part over to the person on its right, who packs it.

Repository: `f-bridge-kitakyu/g1-label-handover` (private)

## Pipeline

| # | Step | Description |
|---|------|-------------|
| 1 | Recognize part | Detect and classify the part in front of the robot |
| 2 | Decide label | Recognize the candidate labels, then link the part to the label it needs |
| 3 | Read label aloud | Speak the chosen label text (TTS) |
| 4 | Pick label | Pick up the chosen label |
| 5 | Apply label | Stick the label on the part |
| 6 | Hand over | Move the part to the right, to the human operator |
| – | (Human) Pack | The human packs the labeled part |

```mermaid
flowchart LR
    A[1. Recognize part] --> B[2. Decide label<br/>part ↔ label]
    B --> C[3. Read label aloud]
    C --> D[4. Pick label]
    D --> E[5. Apply label]
    E --> F[6. Move part right]
    F --> G((Human packs))
```

## Architecture Approach

- **Motion = teleop replay.** G1 motions (pick, apply, hand over) are recorded via teleoperation and replayed as-is. No learned policy for now.
- **Perception decides _which_ motion to replay.** Steps 1–3 run on perception + logic. Steps 4–6 replay recorded motion clips.
- **Working assumption (to confirm):** because the motions are fixed recordings, the label candidates and the part must sit at fixed, known positions (slots). Perception picks the slot, and the pipeline replays the motion clip recorded for that slot.
- The part → label rules live in a config file (a master table), not in code.

## Tech Stack

| Area | Choice | Status |
|------|--------|--------|
| Language | Python | Decided |
| Robot | Unitree G1 | Decided |
| Teleop recording / replay | TBD (candidates: Unitree official teleop such as `xr_teleoperate`, LeRobot dataset format) | **TBD** |
| Part recognition | Object detection (YOLO or similar) | Decided (model TBD) |
| Label recognition | OCR (engine TBD) | Decided (engine TBD) |
| Text-to-speech | TBD | **TBD** |
| Hand / gripper | TBD | **TBD** |

Update this table when a TBD item is decided.

## Directory Layout (planned — not created yet)

```
g1-label-handover/
├── src/g1_label_handover/
│   ├── perception/   # part detection (step 1) + label OCR (step 2)
│   ├── matching/     # part → label decision (step 2)
│   ├── speech/       # TTS (step 3)
│   ├── motion/       # teleop recording / replay (steps 4–6)
│   └── pipeline.py   # runs steps 1–6 in order
├── configs/          # part → label master, slot positions, motion clip map
├── scripts/          # one-off tools (record teleop, calibrate camera, etc.)
├── data/             # teleop recordings, captured images (git-ignored)
└── tests/
```

Keep each pipeline step in its own module so it can be tested and swapped on its own.

## Development Rules

### Environment
- Use the project virtual environment `.venv` (create with `uv venv`). Never install into the global Python.
- Install packages via `/install <package>` (supply-chain check), not raw `pip install`.

### Git
- Commit message: `#<issue_number> <type>:<descriptive_words>` (e.g. `#3 add:yolo_part_detector`)
- Branch: `feature/<issue_number>-<descriptive-words>` (e.g. `feature/3-part-detector`)
- Create the issue first, then link the branch: `gh issue develop <issue_number> -n <branch_name> -b main`
- PR body starts with `Closes #<issue_number>`
- One commit per logical unit
- Never commit `.env`, recorded data, or model weights (see `.gitignore`)

### Testing
- Write unit tests for the perception, matching, and speech logic. They must run without the robot (use saved images or mocks).
- Keep motion replay behind an interface so the pipeline can run in **dry-run mode** (no robot connected).

## Safety (Real Robot)

- **Never send motion commands to the real G1 without explicit confirmation from the operator.**
- Before any replay on the real robot: make sure the workspace is clear, the e-stop / remote is in hand, and the robot is in a safe start pose.
- Test new or edited motion clips at reduced speed first.
- Dry-run (no robot) is the default. Real-robot execution must be opt-in (for example, an explicit `--real` flag).
