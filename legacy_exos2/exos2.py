#!/usr/bin/python3

import atexit
import serial
import struct
import logging
import numpy as np
from flask import Flask, request, jsonify

app = Flask(__name__)
logging.basicConfig(level=logging.INFO)


class MountController:
    def __init__(self, port='/dev/ttyUSB0'):
        self.prefix = b'\x55\xaa\x01\x09'
        self.cmds = {
            'null': b'\x00',
            'east': b'\x01',
            'west': b'\x02',
            'north': b'\x04',
            'south': b'\x08',
            'stop': b'\x1d',
            'park': b'\x1e',
            'site': b'\x1f',
            'disc': b'\x22',
            'goto': b'\x23',
            'sync': b'\x24',
            'set_site': b'\x25',
            'set_data': b'\x26',
            'pos': b'\xff'
        }
        self.ser = serial.Serial(port, 9600, timeout=3)
        self.write_command('site')
        self.lan, self.lat = self.read_float()
        logging.info(f"Mount initialized at site: LAN={self.lan}, LAT={self.lat}")

    def write_command(self, cmd, arg1=b'\x00\x00\x00\x00', arg2=b'\x00\x00\x00\x00'):
        command = self.prefix + self.cmds[cmd] + arg1 + arg2
        logging.debug(f'Sending command "{cmd}": {command.hex()}')
        self.ser.write(command)

    def write_float_command(self, cmd, arg1: float, arg2: float):
        b_arg1 = struct.pack('<f', arg1)
        b_arg2 = struct.pack('<f', arg2)
        self.write_command(cmd, b_arg1, b_arg2)

    def read_float(self):
        data = self.ser.read(13)
        if len(data) == 13:
            ret1 = struct.unpack('<f', data[-8:-4])
            ret2 = struct.unpack('<f', data[-4:])
            return ret1[0], ret2[0]
        return None, None

    def get_position(self):
        self.write_command('pos')
        return self.read_float()

    def park(self):
        self.write_command('park')

    def goto(self, ra, dec):
        self.write_float_command('goto', ra, dec)

    def move_relative(self, dra, ddec):
        ra, dec = self.get_position()
        if ra is None or dec is None:
            return None, None, None, None

        ra_new, dec_new = self.add_angles(ra, dec, dra, ddec)
        if not self.validate_coordinates(ra_new, dec_new):
            return ra, dec, None, None

        self.goto(ra_new, dec_new)
        return ra, dec, ra_new, dec_new

    def add_angles(self, ra, dec, dra_deg, ddec_deg):
        ra = ra * 15 + dra_deg
        dec = dec + ddec_deg

        ra = ra / 180. * np.pi
        dec = dec / 180. * np.pi

        X = np.sin(ra) * np.cos(dec)
        Y = np.cos(ra) * np.cos(dec)
        Z = np.sin(dec)

        rho = np.sqrt(X * X + Y * Y)
        dec_new = np.arctan2(Z, rho) / np.pi * 180.
        ra_new = np.arctan2(X, Y) / np.pi * 180 / 15 % 24.
        return ra_new, dec_new

    def validate_coordinates(self, ra, dec):
        return (0 <= ra <= 24) and (-90 <= dec <= 90)

    def disconnect(self):
        self.write_command('disc')
        self.ser.close()


# Instantiate controller
mount = MountController()

# Clean exit
def cleanup():
    logging.info("Disconnecting mount...")
    mount.disconnect()

atexit.register(cleanup)

# ----- API ROUTES -----

@app.route('/exos2/park', methods=['POST'])
def api_park():
    mount.park()
    return jsonify({"status": "ok", "action": "park"}), 200

@app.route('/exos2/goto', methods=['POST'])
def api_goto():
    data = request.get_json()
    ra = data.get('ra')
    dec = data.get('dec')
    if ra is None or dec is None:
        return jsonify({"error": "Missing 'ra' or 'dec'"}), 400
    if not mount.validate_coordinates(ra, dec):
        return jsonify({"error": "RA or DEC out of range"}), 400
    mount.goto(ra, dec)
    return jsonify({"status": "ok", "action": "goto", "ra": ra, "dec": dec}), 200

@app.route('/exos2/move', methods=['POST'])
def api_move():
    data = request.get_json()
    dra = data.get('dra')
    ddec = data.get('ddec')
    if dra is None or ddec is None:
        return jsonify({"error": "Missing 'dra' or 'ddec'"}), 400
    ra, dec, ra_new, dec_new = mount.move_relative(dra, ddec)
    if ra_new is None or dec_new is None:
        return jsonify({"error": "Move would result in invalid coordinates"}), 400
    return jsonify({
        "status": "ok",
        "action": "move",
        "from": {"ra": ra, "dec": dec},
        "to": {"ra": ra_new, "dec": dec_new}
    }), 200

@app.route('/exos2/pos', methods=['GET'])
def api_pos():
    ra, dec = mount.get_position()
    if ra is None or dec is None:
        return jsonify({"error": "Unable to read position"}), 500
    return jsonify({"status": "ok", "ra": ra, "dec": dec}), 200


if __name__ == '__main__':
    app.run(host='0.0.0.0', port=5001)
