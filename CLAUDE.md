# CLAUDE.md

Guidance for Claude Code (and humans) working in this repository.

## Project Overview

Hackathon product using a **Unitree G1** humanoid robot.
A labeled part arrives from the person on the robot's left. The robot looks at it with its head camera and checks whether the label matches the part, using a mapping definition (part → correct label).

- **Match** → the robot pushes the part to the right, to the person who packs it.
- **Mismatch** → the robot pushes the part back to the left (upstream) for relabeling.

The robot does **not** grasp parts, pick or apply labels, or speak. It only pushes (slides) the part with its hand.

Repository: `f-bridge-kitakyu/g1-label-handover` (private)

## Pipeline

| # | Step | Description |
|---|------|-------------|
| 1 | Receive part | A labeled part arrives from the left at the inspection position |
| 2 | Recognize part | Object detection on the head camera image identifies the part type |
| 3 | Read label | OCR reads the label text on the part |
| 4 | Verify | Compare (part type, label text) with the mapping definition |
| 5a | Match → push right | Replay `hand_over_right`: push the part to the person on the right |
| 5b | Mismatch → push left | Replay `return_left`: push the part back to the left |
| – | (Human) Pack | The person on the right packs the part |

```mermaid
flowchart LR
    A[1. Receive part<br/>from left] --> B[2. Recognize part]
    B --> C[3. Read label<br/>OCR]
    C --> D{4. Matches mapping<br/>definition?}
    D -- Match --> E[5a. Push right<br/>hand_over_right]
    E --> F((Human packs))
    D -- Mismatch --> G[5b. Push left<br/>return_left]
```

## Architecture Approach

- **Motion = teleop replay.** Two clips, each recorded end to end via teleoperation and replayed as-is. No learned policy.
  - `hand_over_right`: standby → push the part to the right → standby
  - `return_left`: standby → push the part back to the left → standby
- **Hand:** 5 fingers, held in a fixed pose. The hand only pushes the part. No finger control is needed.
- **Perception + verification choose _which_ clip to replay.** Steps 2–4 are perception and logic. Step 5 replays one of the two clips.
- **Mapping definition lives in config, not code.** It is a table of part type → correct label text (planned: `configs/label_map.yaml`).
- **Teleop data arrives late.** Until it arrives, motion is a mock behind the motion interface. Build and test everything else against the mock first. Do not block on motion data.

### Recording Conditions

Agree on these and hand them to the teleop recorder **before** recording (#5 B0). If the recording breaks them, the data cannot be used.

- Inspection position: the marked position on the table (#5 B4)
- Standby pose: both arms out of the head camera's view
- Every clip starts and ends at the standby pose
- Clip names: `hand_over_right`, `return_left`
- File format and rate: request ours if we can choose; otherwise adapt to what arrives (#5 B1)

### Working Assumptions (to confirm)

- The part is always placed at the marked inspection position in the same orientation, so the recorded push moves it correctly.
- The label faces the head camera when the robot is at the standby pose.
- If detection or OCR fails or is unsure, the result is **Mismatch** (push left). Sending a wrong label on to packing is worse than an extra check.

## Development Order

Motion data arrives late, so motion work comes last. Phases 1–3 run with the motion mock.

| Phase | Tasks | Done when |
|-------|-------|-----------|
| 1. Prepare | Part/label list (#6 K1), recording conditions (#5 B0), inspection mark (#5 B4), head camera check in a temporary pose (#7 C1), arrival trigger (#8 E0), skeleton (#2) | Part/label list and recording conditions are fixed and handed to the recorder |
| 2. Build parts | Image collection (#7 C2), verification (#6 D1–D3), perception (#7 C3–C5) | Verification tests pass; part type and OCR work on saved images |
| 3. Dry-run integration | #8 E1–E2 (motion = mock) | Image → verdict → clip choice runs end to end without the robot |
| (parallel) Record | Teleop recording (#5 B5) | Both clips arrive |
| 4. Add motion | Check data format (#5 B1), fix standby pose + re-shoot camera check (#5 B2, #7 C1), replay script (#5 B3), repeatability test (#5 B6) | Recorded clips replay and move the part to the target position |
| 5. Real robot & demo | #8 E3–E4 | Match and mismatch both work on the real robot; rehearsal done |

## Tech Stack

| Area | Choice | Status |
|------|--------|--------|
| Language | Python | Decided |
| Robot | Unitree G1 | Decided |
| Camera | G1 head camera | Decided |
| Hand | 5-finger hand, held in a fixed pose (push only) | Decided |
| Teleop recording / replay | TBD (data arrives later; format checked in #5 B1. Candidates: `xr_teleoperate`, LeRobot dataset format) | **TBD** |
| Part recognition | Object detection (YOLO or similar) | Decided (model TBD) |
| Label recognition | OCR (engine TBD) | Decided (engine TBD) |

Update this table when a TBD item is decided.

## Directory Layout (planned — not created yet)

```
g1-label-handover/
├── src/g1_label_handover/
│   ├── perception/     # part detection (step 2) + label OCR (step 3)
│   ├── verification/   # compare with the mapping definition (step 4)
│   ├── motion/         # replay hand_over_right / return_left (step 5); mock until teleop data arrives
│   └── pipeline.py     # runs steps 1–5 in order
├── configs/            # mapping definition, motion clip map
├── scripts/            # one-off tools (capture images, calibrate camera, etc.)
├── data/               # teleop recordings, captured images (git-ignored)
└── tests/
```

Keep each pipeline step in its own module so it can be tested and swapped on its own.

## Development Rules

### Environment
- Use the project virtual environment `.venv` (create with `uv venv`). Never install into the global Python.
- Install packages via `/install <package>` (supply-chain check), not raw `pip install`.

### Git
- Commit message: `#<issue_number> <type>:<descriptive_words>` (e.g. `#6 add:label_map_config`)
- Branch: `feature/<issue_number>-<descriptive-words>` (e.g. `feature/6-label-map`)
- Create the issue first. Create the branch when the work on that issue starts: `gh issue develop <issue_number> -n <branch_name> -b main --checkout`
- PR body starts with `Closes #<issue_number>`
- One commit per logical unit
- Never commit `.env`, recorded data, or model weights (see `.gitignore`)

### Testing
- Write unit tests for perception and verification. They must run without the robot (use saved images or mocks).
- Test verification with both match and mismatch cases, including OCR failure (must give Mismatch).
- Keep motion replay behind an interface with a mock, so the pipeline runs in **dry-run mode** (no robot, no teleop data).

## Safety (Real Robot)

- **Never send motion commands to the real G1 without explicit confirmation from the operator.**
- Before any replay on the real robot: make sure the workspace is clear, the e-stop / remote is in hand, and the robot is in the standby pose.
- The people on both sides (left and right) are inside the robot's reach. Tell them before each real-robot run.
- The robot pushes parts toward the person on the right. Keep push distance and speed low, and stop at the handover zone.
- Test new or edited motion clips at reduced speed first.
- Dry-run (no robot) is the default. Real-robot execution must be opt-in (for example, an explicit `--real` flag).
