"""PC2 につながったカメラの口（/dev/video0〜5）のうち、画像が取れる番号を探す。★G1 の中の PC（PC2）で動かす

取れた番号の画像を videoN.jpg に保存するので、カラーの番号を確かめる
（RealSense D435i では、ふつう 4 がカラー、2 が赤外線）。その番号を cam_stream.py に渡す。
    conda activate teleimager
    python find_camera.py
"""

import cv2

for i in range(6):
    cap = cv2.VideoCapture(i)
    ok, f = cap.read() if cap.isOpened() else (False, None)
    print(i, ok, None if f is None else f.shape)
    if ok:
        cv2.imwrite(f"video{i}.jpg", f)
    cap.release()
