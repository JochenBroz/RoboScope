#!/usr/bin/python3
import io
import time  # Hinzugefügt für die Wartezeit
from flask import Flask, jsonify, request, send_file
from picamera2 import Picamera2
from libcamera import Transform

# Globale Instanz für die Kamera
tuning = Picamera2.load_tuning_file("./imx477_noir.json")
picam2 = Picamera2(tuning=tuning)

# Eine Standard-Konfiguration für Einzelbilder erstellen und anwenden
config = picam2.create_still_configuration(transform=Transform(hflip=True, vflip=True))
picam2.configure(config)
picam2.start()

# Flask-Anwendung initialisieren
app = Flask(__name__)

# --- NEUER ENDPUNKT ---
@app.route('/camera/seek', methods=['GET'])
def seek_capture():
    """
    Führt eine 5-sekündige Langzeitbelichtung mit Gain 16 durch.
    Setzt die Kamera danach wieder in den Automatikmodus.
    """
    try:
        # Setze die Steuerung für die Langzeitbelichtung
        # Wichtig: Automatische Belichtung (AeEnable) muss aus sein!
        print("Stelle manuelle Steuerung ein: 5s Belichtung, Gain 16")
        controls = {
            "AeEnable": False,
            "ExposureTime": 5000000,  # 5 Sekunden in Mikrosekunden
            "AnalogueGain": 16.0
        }
        picam2.set_controls(controls)
        
        # Gib der Kamera einen Moment, um die Einstellungen zu übernehmen.
        # Bei Langzeitbelichtung ist dies wichtig.
        time.sleep(1)
        
        # Bild in einen In-Memory-Buffer aufnehmen
        print("Nehme Bild auf...")
        buffer = io.BytesIO()
        picam2.capture_file(buffer, format='jpeg')
        buffer.seek(0)
        print("Bild aufgenommen.")
        
        return send_file(
            buffer,
            mimetype='image/jpeg',
            as_attachment=False,
            download_name='long_exposure.jpg'
        )
        
    except Exception as e:
        return jsonify({"error": str(e)}), 500
    finally:
        # WICHTIG: Setze die Kamera wieder in den Automatikmodus,
        # damit andere Endpunkte wie 'getPicture' wie erwartet funktionieren.
        print("Setze Kamerasteuerung auf Automatik zurück.")
        picam2.set_controls({"AeEnable": True})


# --- Bestehende Endpunkte ---

@app.route('/camera/getPicture', methods=['GET'])
def get_picture():
    """Nimmt ein Standardbild mit automatischen Einstellungen auf."""
    try:
        buffer = io.BytesIO()
        picam2.capture_file(buffer, format='jpeg')
        buffer.seek(0)
        return send_file(
            buffer,
            mimetype='image/jpeg',
            as_attachment=False,
            download_name='image.jpg'
        )
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@app.route('/camera/getControls', methods=['GET'])
def get_controls():
    """Liest die aktuellen Kameraeinstellungen."""
    try:
        metadata = picam2.capture_metadata()
        controls_data = {
            "exposure_time": metadata.get("ExposureTime"),
            "analogue_gain": metadata.get("AnalogueGain"),
            "awb_gains": metadata.get("ColourGains")
        }
        return jsonify(controls_data)
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@app.route('/camera/setControls', methods=['POST'])
def set_controls():
    """Setzt manuelle Kameraeinstellungen."""
    if not request.is_json:
        return jsonify({"error": "Request must be JSON"}), 400
        
    data = request.get_json()
    try:
        new_controls = {}
        new_controls['AeEnable'] = False
        new_controls['AwbEnable'] = False

        if 'exposure_time' in data:
            new_controls['ExposureTime'] = int(data['exposure_time'])
        if 'analogue_gain' in data:
            new_controls['AnalogueGain'] = float(data['analogue_gain'])
        if 'awb_gains' in data and isinstance(data['awb_gains'], list) and len(data['awb_gains']) == 2:
            new_controls['ColourGains'] = tuple(data['awb_gains'])

        picam2.set_controls(new_controls)
        return jsonify({"status": "success", "applied_controls": data})
    except Exception as e:
        return jsonify({"error": str(e)}), 500

if __name__ == '__main__':
    app.run(host='0.0.0.0', port=5000)
