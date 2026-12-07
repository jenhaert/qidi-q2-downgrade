# Kalibrierung und Funktionsabnahme nach dem Umbau

Diese Anleitung führt vom „Klipper meldet ready" zur „der Drucker druckt mehrfarbig". Jeder Abschnitt endet mit einer Prüfung; wo ein Handgriff am Gerät nötig ist, steht **HALT — Handgriff** davor.

**Voraussetzung:** `scripts/q2-detect.sh` meldet `empfehlung=fertig`, Klipper ist `ready`, die MCU-Versionen sind `KLP_MCU_MAIN_V2_1.0.4` / `KLP_MCU_THR_V2_1.0.5` / Box `V2_1.1.3`.

## 1. Trockenlauf der Achsen (kein Filament, keine Heizung)

```bash
# über die Weboberfläche oder:
curl -s "http://<PRINTER_IP>:7125/printer/gcode/script?script=G28" >/dev/null
curl -s "http://<PRINTER_IP>:7125/printer/gcode/script?script=G0%20X100%20Y100%20Z50%20F3000" >/dev/null
```

**Prüfung:** `homed_axes=xyz`, keine `MCU shutdown`-Meldung, alle drei Lüfter drehen hörbar an, Bett bleibt kalt.

## 2. Heizungen und Sensoren (beaufsichtigt)

```bash
curl -s "http://<PRINTER_IP>:7125/printer/objects/query?heater_bed&extruder&heater_generic%20heater_box1" \
  | python3 -m json.tool | head -30
```

**Prüfung:** Raumtemperatur plausibel (±3 °C zwischen Bett, Düse, Kammer), Box-Heizer `heater_box1` meldet Werte, kein `verify_heater`-Fehler im Log.

**HALT — Handgriff:** Düse auf 200 °C, Bett auf 60 °C aufheizen lassen und mit der Hand **in sicherer Entfernung** prüfen, dass die Temperaturanzeige innerhalb von 60 s steigt und nicht überschwingt. Bei Überschwingen > 15 K sofort `M112`.

## 3. Z-Offset

```bash
curl -s "http://<PRINTER_IP>:7125/printer/objects/query?probe"   # letzter Wert
```

**HALT — Handgriff:** Papier-Test unter der Düse an der Bettmitte. Erwartet: leichter Widerstand, Papier lässt sich ziehen, aber nicht schieben. Korrektur über `Z_OFFSET_APPLY_PROBE` in 0,02-mm-Schritten, danach `SAVE_CONFIG`.

## 4. Bettvermessung

```bash
curl -s "http://<PRINTER_IP>:7125/printer/gcode/script?script=BED_MESH_CALIBRATE" >/dev/null
sleep 240
curl -s "http://<PRINTER_IP>:7125/printer/objects/query?bed_mesh" | python3 -m json.tool | head -25
```

**Prüfung:** Messbereich ≤ 0,6 mm zwischen Minimum und Maximum; größere Abweichung heißt mechanisch nachstellen, nicht per Mesh kaschieren.

## 5. Vier Slots — Laden und Entladen

**HALT — Handgriff:** Vier Filamentrollen einlegen (Slot 1–4), Enden bis zum Anschlag einführen.

```bash
for s in 0 1 2 3; do
  curl -s "http://<PRINTER_IP>:7125/printer/gcode/script?script=MMU_CHANGE_TOOL%20TOOL=$s" >/dev/null
  sleep 45
  curl -s "http://<PRINTER_IP>:7125/printer/objects/query?mmu" | python3 -c 'import sys,json;d=json.load(sys.stdin)["result"]["status"]["mmu"];print({k:v for k,v in d.items() if k in ("tool","gate","filament_pos","num_gates")})'
done
```

**Prüfung je Slot:** `gate` entspricht dem Slot, Filament erreicht die Düse, Extrusion möglich, kein `mmu`-Fehler. Danach jeden Slot entladen (`MMU_UNLOAD`), Sensor meldet „leer".

**Abbruchkriterium:** Ein Slot fördert nicht innerhalb von 45 s → anhalten, Slot-Mechanik prüfen; nicht mit erhöhter Motorlast nachhelfen.

## 6. Trocknungstest (beaufsichtigt, nie unbeaufsichtigt)

```bash
curl -s "http://<PRINTER_IP>:7125/printer/objects/query?heater_generic%20heater_box1&temperature_sensor%20heater_temp_a_box1" | python3 -m json.tool
```

**HALT — Handgriff:** Trocknung über das Display starten, 30 Minuten **daneben bleiben**.

**Prüfung:** Kammer-Temperatur steigt monoton, bleibt unter dem Sollwert, beide Box-Sensoren (`heater_temp_a_box1`, `heater_temp_b_box1`) laufen mit, kein `verify_heater`-Abbruch, Lüfter läuft. Sollwert nach Herstellerangabe des Filaments; im Zweifel 45 °C für PLA.

**Sofort abbrechen bei:** Temperatur > Soll + 10 K, Rauchgeruch, oder wenn ein Sensor einfriert (Wert bleibt konstant, während der andere steigt).

## 7. Kleiner Mehrfarbdruck

**HALT — Handgriff:** Druckplatte reinigen, Haftung prüfen, Objekt mit 3 Farbwechseln und ≤ 20 g Filament wählen.

```bash
# Datei hochladen
curl -s -F "file=@test.3mf" "http://<PRINTER_IP>:7125/server/files/upload" >/dev/null
curl -s -X POST "http://<PRINTER_IP>:7125/printer/print/start?filename=test.gcode" >/dev/null
```

**Prüfung während des Drucks:** erster Farbwechsel ohne Unterbrechung, kein `mmu`-Retry-Sturm, keine Temperaturwarnung, Cutter/Retract sauber. **Nach dem Druck:** alle vier Slots wieder auf Ausgangsposition, keine Filamentreste in der Düse.

## 8. Abschluss

```bash
cd qidi-q2-downgrade && ./scripts/verify-aio.sh 2>/dev/null || bash scripts/verify_aio.sh
```

**Prüfung:** HelixScreen-Dienst aktiv, MMU-Objekte vorhanden, Klipper `ready`. Erst danach die Rücksicherung (`/home/mks/mudstockbackups/`) als „abgenommen" markieren und aufbewahren.

## Wenn etwas schiefgeht

| Symptom | Erste Maßnahme |
|---|---|
| Klipper `MCU shutdown` | `FIRMWARE_RESTART`; bleibt es, Log sichern und Ursache suchen, nicht mehrfach neu starten |
| Slot fördert nicht | Filamentende prüfen, `MMU_UNLOAD` je Slot, Mechanik von Hand — keine Motorstrom-Erhöhung |
| Temperatur steigt nicht | Heizpatrone/Thermistor-Stecker prüfen, `verify_heater`-Log lesen, **nicht** die Limits erhöhen |
| Display schwarz | Dienststatus prüfen; HelixScreen-Installation ist von der Firmware unabhängig rückrollbar (`revert_to_backup` im AIO) |
