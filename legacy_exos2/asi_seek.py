#!/usr/bin/python3

# Start camera on seek mode (high gain, max binning, large gamma spread, high frequency)
import zwoasi as asi
import cv2
import sys
import numpy as np
from datetime import datetime

# parse arguments
gain = 250
time = 2
file = datetime.now().strftime('seek.png')

if len(sys.argv) > 1:
  gain = int(sys.argv[1])
if len(sys.argv) > 2:
  time = float(sys.argv[2])
if len(sys.argv) > 3:
  file = sys.argv[3]
time = int(time * 1000000)


def set_cam_default_settings(cam):
    for control, settings in cam.get_controls().items():
        if settings['IsWritable']:
            cam.set_control_value(settings['ControlType'],
                                  settings['DefaultValue'])
    props = cam.get_camera_property()
    cam.set_roi_start_position(0, 0)
    cam.set_roi_format(props['MaxWidth'],
                       props['MaxHeight'],
                       1,
                       asi.ASI_IMG_RAW16)

def seek_mode(cam):
    set_cam_default_settings(cam)
    controls = cam.get_controls()
    props = cam.get_camera_property()
    # gain
    control = controls['Gain']
    cam.set_control_value(control['ControlType'], 300+0*control['MaxValue'])

    # Exposure
    control = controls['Exposure']
    cam.set_control_value(control['ControlType'], 500000)

    # Offset
    control = controls['Offset']
    cam.set_control_value(control['ControlType'], 10)

    # HardwareBin
    control = controls['HardwareBin']
    cam.set_control_value(control['ControlType'], 1)
    cam.set_roi_start_position(0, 0)
    cam.set_roi_format(int(int(props['MaxWidth']/32)*32/4),
                       int(int(props['MaxHeight']/32)*32/4),
                       4,
                       asi.ASI_IMG_RAW16)

if asi.zwolib is None:
    asi.init('libASI/libASICamera2.so')

num_cam = asi.get_num_cameras()
lst_cam = asi.list_cameras()
print(lst_cam)
cam = asi.Camera(0)

set_cam_default_settings(cam)
seek_mode(cam)

cam.set_control_value(asi.ASI_EXPOSURE, time)
cam.set_control_value(asi.ASI_GAIN, gain)

while(True):
    # Capture frame-by-frame
    img = cam.capture()
    median = np.median(img)
    print('Image median: ',median)
    img = img - median
    img = img / np.max(img)
    img = np.clip(img, 0, 1)
    img = np.power(img, 0.25)
    img = (img*255).astype('uint8')
    cv2.imshow('frame', img)
    if cv2.waitKey(1000) & 0xFF == ord('q'):
        break

# When everything done, release the capture
cv2.destroyAllWindows()
cv2.waitKey(1)

cv2.imwrite(file, img)
