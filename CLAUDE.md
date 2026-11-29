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
- **Mapping definition lives in config, not code.** It is a table of part name → correct label text (`configs/label_map.yaml`; dummy until #6 K1).
- **Teleop data arrives late.** Until it arrives, motion is a mock behind the motion interface. Build and test everything else against the mock first. Do not block on motion data.
- **Current clips are taught by hand.** Both clips were recorded by moving the arm by hand (`robot/arm_clip.py teach`) and are replayed through `rt/arm_sdk`. The legs stay with the G1 controller. Both pushes use the left hand only.
  - `configs/g1.yaml` maps `hand_over_right` → `push_right` and `return_left` → `push_left`.
  - The recordings are committed in `motion/clips/` (`arm_clip.clip_dir`), so a fresh clone replays the same motion.
  - `robot/` (`arm_clip.py`, `robot_actions.py`, `safety.py`, `mode_switch.py`) needs `unitree_sdk2py` and CycloneDDS. It runs with the Python of the hackathon environment `humanoid_hackathon_env` (`arm_clip.env_dir`), not this repo's environments.
  - `motion/arm_clip_player.py` runs `robot/arm_clip.py play <clip> --clips-dir motion/clips` as a subprocess. `pixi run g1 arm …` (`g1.py`) runs it by hand.
  - To re-teach a clip, follow `docs/g1_setup.md`「腕の動きを記録し直す（再学習）」, then merge the changed JSON through a PR. Re-teaching under the same name needs no config change.
- **Perception on the real G1** (`configs/g1.yaml`):
  - `part_detector: yolo` with the team's YOLO11n (`perception/models/parts_yolo11n.pt`, classes 0 green / 1 black / 2 white).
    - `yolo.backend: numpy` runs it with NumPy only (`perception/yolo_numpy.py`) in the default environment. That loader whitelists names and never executes pickle code.
    - `backend: ultralytics` runs it in the `vision` environment.
  - `label_reader: digit` reads the handwritten number on the blue sticky note inside the part's box (`detector.box_for`). It matches templates in `perception/models/label_digits.json`. `paddleocr` also works in the `vision` environment.
  - `configs/label_map_g1.yaml` maps class_id → label digits: 0 = 1, 1 = 2, 2 = 3 (from the reference photo).
  - `inspection_roi` limits detection to the inspection position, so a part that was already pushed aside is ignored.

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
| Language | Python 3.11 | Decided |
| Environment | Pixi (conda-forge) | Decided |
| Robot | Unitree G1 | Decided |
| Camera | G1 head camera, streamed from PC2 as MJPEG (`camera/pc2/cam_stream.py`) and received by `camera/unitree_live.py` | Decided |
| Hand | 5-finger hand, held in a fixed pose (push only) | Decided |
| Teleop recording / replay | Hand-taught keyframe clips (`robot/arm_clip.py`, `rt/arm_sdk`, run with the `humanoid_hackathon_env` Python), replayed by `motion/arm_clip_player.py`. Teleop data may replace them later (#5 B1) | Decided (for now) |
| Part recognition | Object detection (YOLO). Real G1: YOLO11n trained on our parts (`perception/models/parts_yolo11n.pt`, NumPy or ultralytics). Image trial: `yolo26n.pt` pretrained on COCO | Decided |
| Label recognition | Real G1: handwritten number on the blue sticky note, template matching (`perception/digit_label_reader.py`). OCR: PaddleOCR (PP-OCRv6 small) on the part's box crop, digits only | Decided (engine TBD, #7 C4) |

Update this table when a TBD item is decided.

## Directory Layout

Flat layout: no `src/` and no package-name folder. Run everything from the repo root.

```
g1-label-handover/
├── main.py            # CLI: reads config, builds components (mock or real), passes them to Pipeline
├── g1.py              # G1 tools: `g1 check` (connection), `g1 image` (perception on saved images), `g1 arm / mode / battery`
├── pipeline.py        # flow: capture → detect → read → verify → play
├── camera/            # mock.py (black image), image_files.py (saved images), unitree_live.py (head camera live video)
│   └── pc2/           # cam_stream.py / find_camera.py: run on the G1's PC2, not in this environment
├── perception/        # mock.py, yolo_detector.py (part → class_id) + yolo_numpy.py, paddle_ocr_reader.py / digit_label_reader.py (label → digits)
│   └── models/        # parts_yolo11n.pt, label_digits.json (committed; see MODELS.md)
├── verification/      # verify.py: load_label_map() + verify()
├── motion/            # mock.py (logs the clip name), arm_clip_player.py (replays the recorded arm clips)
│   └── clips/         # push_right.json / push_left.json: the hand-taught arm clips (committed)
├── robot/             # arm_clip.py, robot_actions.py, safety.py, mode_switch.py (need unitree_sdk2py)
├── configs/
│   ├── default.yaml   # which implementation to use, mock scenario, paths
│   ├── label_map.yaml # mapping definition (dummy until #6 K1)
│   ├── images.yaml    # saved images → YOLO + PaddleOCR (motion = mock)
│   ├── label_map_coco.yaml # mapping for images.yaml: COCO class_id → label digits
│   ├── g1.yaml        # real G1: live head camera + YOLO11n + label digits + recorded arm clips
│   └── label_map_g1.yaml # mapping for g1.yaml: 0 green = 1, 1 black = 2, 2 white = 3
├── scripts/           # make_sample_images.py (sample images for images.yaml)
├── docs/              # g1_setup.md: connect to the G1 and run the use case end to end
├── tests/
├── data/              # captured / sample images (git-ignored)
├── weights/           # downloaded YOLO / PaddleOCR models (git-ignored)
├── outputs/logs/      # one JSONL file per run (git-ignored)
└── pixi.toml
```

## Running

```bash
pixi install          # first time only
pixi run demo         # run the mock scenario once (1 match, 4 mismatches) and exit
pixi run start        # Enter = process one part, q = quit
pixi run test         # unit tests (no robot needed)
pixi run python main.py --config <file> [--auto] [--real] [--log-dir <dir>]

pixi run -e vision samples   # write sample images to data/samples/
pixi run -e vision images    # judge each image in data/samples/ with YOLO + PaddleOCR (configs/images.yaml)

pixi run live         # view the G1 head camera (PC2 must run camera/pc2/cam_stream.py)
pixi run clips        # check the registered arm clips (the robot does not move)
pixi run g1 check     # check the connection to the G1 step by step (the robot does not move)
pixi run g1 image <image> [--save out.jpg]   # run the configs/g1.yaml perception on a saved image
pixi run g1 arm status | reset --real | play <clip> --real --speed 0.5 | teach <clip> --real
pixi run python main.py --config configs/g1.yaml --real   # real G1 (Enter = one part)
pixi run python main.py --config configs/g1.yaml --dry    # same config, but the arm does not move (motion = mock, no --real)
```

`--dry` swaps only the motion for the mock. Camera, perception, and verification follow the config, so a real config can be tried on the live head camera without moving the arm. `--dry` and `--real` cannot be used together.

Connecting to the G1 (LAN, PC2 camera, modes) and running the use case end to end: `docs/g1_setup.md`.

With `configs/images.yaml`, YOLO looks only for the class_ids in the mapping definition (people and other objects are ignored), PaddleOCR reads the crop of that part's box, and the largest digit text is taken as the label. Models download to `weights/` on first use.

Each part prints one line (e.g. `#2 NG part=part_B label=LBL-X expected=LBL-B → return_left`) and is appended to `outputs/logs/<timestamp>.jsonl`. On any camera or motion error the run stops, because the robot state is unknown.

## Code Conventions

- Keep it light: no interface / Protocol layer and no strict data types. Components agree only on method names:
  - camera: `capture() -> image` (`np.ndarray`, BGR)
  - part detector: `detect(image) -> part name (str) or None`
  - label reader: `read(image) -> label text (str) or None`
  - motion: `play(clip)` with `"hand_over_right"` / `"return_left"`
- Return `None` when unsure. `verify()` turns `None` into mismatch (push left). Perception exceptions are also treated as `None`.
- `pipeline.py` never imports components. `main.py` builds them and passes them in.
- A reader that needs the part's box gets the detector in its constructor and calls `detector.box_for(image)`. `box_for()` reuses the box from the last `detect()` on the same image, so `pipeline.py` and the method names stay the same.
- Stateful components (camera, models, robot connection) are classes. Stateless logic (`verify`) is a function.
- Each folder has an empty `__init__.py`, so local folders win over installed packages with the same name.

### Adding a Real Implementation

1. Add a file in the folder (e.g. `perception/label_reader.py`) with a class that has the method above.
2. Add a branch to the matching `build_*()` in `main.py`. Import inside the branch, so mock runs do not need heavy dependencies.
3. Select it in `configs/default.yaml` (or in a new config file passed with `--config`).

Motion other than `mock` runs only with `--real`, and `--real` asks for confirmation first.

## Development Rules

### Environment
- Pixi (conda-forge), Python 3.11. The environment lives in `.pixi/` (git-ignored). Never install into the global Python.
- Platforms: osx-arm64, linux-64, linux-aarch64. Commit `pixi.lock`.
- Heavy vision packages (YOLO, PaddleOCR) live only in the `vision` environment (`pixi run -e vision ...`). It is solved without the default feature because PaddleX needs `numpy<2.4`, uses PyPI packages, and supports osx-arm64 and linux-64 only (no PaddlePaddle wheel for linux-aarch64).
- Add packages via `/install <package>` (supply-chain check), then `pixi add` with an exact version (`==x.y.z`). No version ranges.

### Git
- Commit message: `#<issue_number> <type>:<descriptive_words>` (e.g. `#6 add:label_map_config`)
- Branch: `feature/<issue_number>-<descriptive-words>` (e.g. `feature/6-label-map`)
- Create the issue first. Create the branch when the work on that issue starts: `gh issue develop <issue_number> -n <branch_name> -b main --checkout`
- PR body starts with `Closes #<issue_number>`
- One commit per logical unit
- Never commit `.env`, recorded data, or model weights (see `.gitignore`)
  - Exception: the hand-taught arm clips in `motion/clips/*.json` are committed so the whole team replays the same motion. They are a few KB of joint angles with no confidential data.
  - Exception: the team's part-detection weights and label templates in `perception/models/` (`!perception/models/*.pt` in `.gitignore`) are committed for the same reason. They are about 5.5 MB with no confidential data. Ultralytics-trained weights fall under AGPL-3.0, so check before distributing outside the team.
  - A changed clip or model goes through a PR like code. Replay a changed clip at speed 0.5 first.

### Testing
- Run with `pixi run test`. Tests must run without the robot (use mocks or saved images).
- Test both match and mismatch, including "not found / not readable" (`None` → mismatch).
- Use the mocks in each folder, or a small inline fake class, to test the pipeline.

## Safety (Real Robot)

- **Never send motion commands to the real G1 without explicit confirmation from the operator.**
- Before any replay on the real robot: make sure the workspace is clear, the e-stop / remote is in hand, and the robot is in the standby pose.
- The people on both sides (left and right) are inside the robot's reach. Tell them before each real-robot run.
- The robot pushes parts toward the person on the right. Keep push distance and speed low, and stop at the handover zone.
- Test new or edited motion clips at reduced speed first.
- Dry-run (mock motion) is the default. Real motion runs only with `--real`, after a confirmation prompt.
- Real motion goes through `robot/arm_clip.py`. It never commands the legs. It moves the arms to the recorded start pose first. It stops and backs off on contact. It stops and announces when the battery is at 20% or less. `main.py` stops the run on any non-zero exit.
- Before a real run, reset the arm pose (`pixi run g1 arm reset --real`) and do not push on the robot's body. A shifted body makes the replay miss the part.
