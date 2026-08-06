#!/usr/bin/env python3
from flask import Flask, Response, send_file, request
import zwoasi as asi
import cv2
import numpy as np
from datetime import datetime
import io
import threading
import os

script_dir = os.path.dirname(os.path.abspath(__file__))
asi_lib_path = os.path.join(script_dir, 'libASI', 'libASICamera2.so.1.14.0715')
print(asi_lib_path)
asi.init(asi_lib_path)

camera = asi.Camera(0)
camera_info = camera.get_camera_property()
lock = threading.Lock()

# Grundeinstellung
def set_seek_mode(cam):
    controls = cam.get_controls()
    cam.set_control_value(controls['Gain']['ControlType'], 300)
    cam.set_control_value(controls['Exposure']['ControlType'], 500000)
    cam.set_control_value(controls['Offset']['ControlType'], 10)
    cam.set_roi_start_position(0, 0)

    max_width = camera_info['MaxWidth']
    max_height = camera_info['MaxHeight']
    binning = 2  # probier 1 oder 2

    # Breite/Höhe auf Vielfache von 32 kürzen
    width = int(max_width // 32) * 32 // binning
    height = int(max_height // 32) * 32 // binning

    cam.set_roi_format(width, height, binning, asi.ASI_IMG_RAW16)


set_seek_mode(camera)

# Flask App
app = Flask(__name__)

# 🔁 Livebild-Generator für MJPEG
def gen_live():
    while True:
        with lock:
            img = camera.capture()
        # Normalisieren & konvertieren
        norm = cv2.normalize(img, None, 0, 255, cv2.NORM_MINMAX)
        img8 = norm.astype(np.uint8)
        # Optional Debayering:
        # img_rgb = cv2.cvtColor(img8, cv2.COLOR_BayerRG2BGR)
        ret, jpeg = cv2.imencode('.jpg', img8)
        if not ret:
            continue
        frame = jpeg.tobytes()
        yield (b'--frame\r\nContent-Type: image/jpeg\r\n\r\n' + frame + b'\r\n')

# 🚀 Endpunkt: Livebild
@app.route('/asi/seek')
def stream():
    return Response(gen_live(),
                    mimetype='multipart/x-mixed-replace; boundary=frame')

# 📸 Endpunkt: Einzelbildaufnahme mit optionalen Parametern
@app.route('/asi/capture')
def capture():
    gain = int(request.args.get('gain', 250))
    exposure = float(request.args.get('exposure', 2.0))  # Sekunden
    exposure_us = int(exposure * 1e6)

    with lock:
        camera.set_control_value(asi.ASI_GAIN, gain)
        camera.set_control_value(asi.ASI_EXPOSURE, exposure_us)
        img = camera.capture()

    # RAW16 normalisieren für Anzeige
    norm = cv2.normalize(img, None, 0, 65535, cv2.NORM_MINMAX)
    img16 = norm.astype(np.uint16)

    # PNG speichern in Speicherpuffer
    buffer = io.BytesIO()
    dateiname = datetime.now().strftime('%Y-%m-%d-%H-%M-%S') + '.png'
    cv2.imwrite('/tmp/' + dateiname, img16)  # falls du Debug willst
    ret, png = cv2.imencode('.png', img16)
    buffer.write(png.tobytes())
    buffer.seek(0)

    return send_file(buffer, mimetype='image/png', as_attachment=False, download_name=dateiname)

# 🏁 Serverstart
if __name__ == '__main__':
    app.run(host='0.0.0.0', port=4999)