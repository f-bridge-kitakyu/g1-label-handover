# CLAUDE.md

Guidance for Claude Code (and humans) working in this repository.

## Project Overview

Hackathon product using a **Unitree G1** humanoid robot.
A labeled part arrives from the person on the robot's left. The robot checks whether the label matches the part, using a mapping definition (part → correct label).

- **Match** → the robot hands the part to the person on its right, who packs it.
- **Mismatch** → the robot returns the part to the left (upstream) for relabeling.

The robot does **not** pick or apply labels, and does **not** speak.

Repository: `f-bridge-kitakyu/g1-label-handover` (private)

## Pipeline

| # | Step | Description |
|---|------|-------------|
| 1 | Receive part | A labeled part arrives from the left at the inspection position |
| 2 | Recognize part | Object detection identifies the part type |
| 3 | Read label | OCR reads the label text on the part |
| 4 | Verify | Compare (part type, label text) with the mapping definition |
| 5a | Match → hand over right | Move the part to the person on the right |
| 5b | Mismatch → return left | Move the part back to the left |
| – | (Human) Pack | The person on the right packs the part |

```mermaid
flowchart LR
    A[1. Receive part<br/>from left] --> B[2. Recognize part]
    B --> C[3. Read label<br/>OCR]
    C --> D{4. Matches mapping<br/>definition?}
    D -- Match --> E[5a. Hand over right]
    E --> F((Human packs))
    D -- Mismatch --> G[5b. Return left]
```

## Architecture Approach

- **Motion = teleop replay.** Two motion clips, recorded via teleoperation and replayed as-is: `hand_over_right` and `return_left`. No learned policy for now.
- **Perception + verification decide _which_ clip to replay.** Steps 2–4 are perception and logic. Step 5 replays one of the two clips.
- **Mapping definition lives in config, not code.** It is a table of part type → correct label text (planned: `configs/label_map.yaml`).
- **Working assumptions (to confirm):**
  - The part is always placed at a fixed inspection position, so the recorded clips can pick it up.
  - The label faces the camera at the inspection position.
  - If detection or OCR fails or is unsure, the result is **Mismatch** (return left). Sending a wrong label on to packing is worse than an extra check.

## Tech Stack

| Area | Choice | Status |
|------|--------|--------|
| Language | Python | Decided |
| Robot | Unitree G1 | Decided |
| Teleop recording / replay | TBD (candidates: Unitree official teleop such as `xr_teleoperate`, LeRobot dataset format) | **TBD** |
| Part recognition | Object detection (YOLO or similar) | Decided (model TBD) |
| Label recognition | OCR (engine TBD) | Decided (engine TBD) |
| Camera | TBD | **TBD** |
| Hand / gripper | TBD | **TBD** |

Update this table when a TBD item is decided.

## Directory Layout (planned — not created yet)

```
g1-label-handover/
├── src/g1_label_handover/
│   ├── perception/     # part detection (step 2) + label OCR (step 3)
│   ├── verification/   # compare with the mapping definition (step 4)
│   ├── motion/         # teleop replay: hand_over_right / return_left (step 5)
│   └── pipeline.py     # runs steps 1–5 in order
├── configs/            # mapping definition, motion clip map
├── scripts/            # one-off tools (record teleop, calibrate camera, etc.)
├── data/               # teleop recordings, captured images (git-ignored)
└── tests/
```

Keep each pipeline step in its own module so it can be tested and swapped on its own.

## Development Rules

### Environment
- Use the project virtual environment `.venv` (create with `uv venv`). Never install into the global Python.
- Install packages via `/install <package>` (supply-chain check), not raw `pip install`.

### Git
- Commit message: `#<issue_number> <type>:<descriptive_words>` (e.g. `#5 add:yolo_part_detector`)
- Branch: `feature/<issue_number>-<descriptive-words>` (e.g. `feature/5-part-detector`)
- Create the issue first, then link the branch: `gh issue develop <issue_number> -n <branch_name> -b main`
- PR body starts with `Closes #<issue_number>`
- One commit per logical unit
- Never commit `.env`, recorded data, or model weights (see `.gitignore`)

### Testing
- Write unit tests for perception and verification. They must run without the robot (use saved images or mocks).
- Test verification with both match and mismatch cases, including OCR failure (must give Mismatch).
- Keep motion replay behind an interface so the pipeline can run in **dry-run mode** (no robot connected).

## Safety (Real Robot)

- **Never send motion commands to the real G1 without explicit confirmation from the operator.**
- Before any replay on the real robot: make sure the workspace is clear, the e-stop / remote is in hand, and the robot is in a safe start pose.
- The people on both sides (left and right) are inside the robot's reach. Tell them before each real-robot run.
- Test new or edited motion clips at reduced speed first.
- Dry-run (no robot) is the default. Real-robot execution must be opt-in (for example, an explicit `--real` flag).
