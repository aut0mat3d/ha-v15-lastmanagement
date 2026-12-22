# Rückfallebenen für kritische Verbraucher / Fallback layers for critical loads

[**Deutsch**](#deutsch) · [**English**](#english)

## Deutsch

Kühl- und Gefriergeräte dürfen nicht „verloren gehen“, wenn V15, Home Assistant oder das Netzwerk ausfallen. Diese
Beigaben sind **unabhängig von V15** und schalten einen Verbraucher wieder ein, wenn er länger als eine maximale
Ausschaltzeit aus ist – egal warum (Abwurf, Handbedienung, verlorener Befehl, Neustart).

| Ebene | Datei | läuft auf | schützt bei Ausfall von |
|---|---|---|---|
| 1 | [`tasmota/v15_watchdog.be`](tasmota/v15_watchdog.be) | Tasmota-Steckdose (ESP32, Berry) | V15, Home Assistant, Server, Netzwerk |
| 2 | [`blueprints/v15_fallback_watchdog.yaml`](blueprints/v15_fallback_watchdog.yaml) | Home Assistant (Automation) | V15 (deaktiviert, falsch konfiguriert, entfernt) |

**Staffelung** – die innere Ebene greift zuerst, äußere nur, wenn innere versagt haben; ein Zufallsanteil verhindert
gleichzeitiges Eingreifen. Beispiel: maximale Ausschaltzeit in V15 30 min → Tasmota 40 min (+0…5) → Blueprint 50 min (+0…5).

### Tasmota-Skript (Ebene 1)
- Voraussetzung: Tasmota mit Berry (ESP32-Varianten, z. B. `tasmota32`). ESP8266 hat kein Berry.
- Werte oben im Skript anpassen (`MAX_OFF_MIN`, `JITTER_MIN`, `CHECK_S`, `RELAY`), Datei als `/autoexec.be` ins
  Dateisystem der Steckdose kopieren (Konsole → Dateisystem verwalten), Steckdose neu starten.
- Zusätzlich empfohlen: `PowerOnState 1` (nach Stromausfall ein).
- Zeit einstellen: `V15WatchdogMaxOff <Minuten>` (0 = Wächter aus, max. 1440), dauerhaft gespeichert. V15 kann sie in
  der Maske des Verbrauchers setzen; `MAX_OFF_MIN` gilt nur, solange nichts gespeichert ist.
- Befehle: `V15WatchdogStatus`; `V15WatchdogPause <Minuten>` für gewolltes Ausschalten (Abtauen, Reinigen; max. 1440,
  verfällt von selbst und mit jedem Neustart); `V15WatchdogPause 0` beendet die Pause.
- Arbeitet zeitgesteuert über die Laufzeit des Geräts (kein NTP, kein WLAN nötig, überlaufsicher), prüft das Relais
  selbst in festen Abständen und wiederholt das Einschalten, bis es an ist.
- Praxistest: Tasmota 15.0.1 (ESP32-C3), Relais von Hand aus → nach 2 min + Zufallsanteil wieder ein (164 s).
- Steckdosen-Weboberfläche mit Passwort schützen (`WebPassword`).

### Blueprint (Ebene 2)
- Blueprint importieren, je Schalter eine Automation anlegen: Schalter, maximale Ausschaltzeit, Zufallsfenster,
  Benachrichtigung bei fehlender Bestätigung.
- Prüft zusätzlich alle 5 Minuten und beim Start von Home Assistant; wiederholt das Einschalten, bis es bestätigt ist.
- Nach einem Neustart von Home Assistant zählt die Ausschaltzeit ab dem Start.
- Laufzeittests: `qa_ha/test_fallback_blueprint.py`.

Zigbee-Steckdosen sind ohne Home Assistant (Koordinator) nicht erreichbar – für Ebene 1 und externe Wächter
WLAN-Steckdosen verwenden.

## English

Refrigerators and freezers must not get "lost" when V15, Home Assistant or the network fail. These add-ons are
**independent of V15** and switch a load on again when it has been off longer than a maximum off time – whatever the
reason (shedding, manual switching, lost command, restart).

| Layer | File | runs on | protects against failure of |
|---|---|---|---|
| 1 | [`tasmota/v15_watchdog.be`](tasmota/v15_watchdog.be) | Tasmota plug (ESP32, Berry) | V15, Home Assistant, server, network |
| 2 | [`blueprints/v15_fallback_watchdog.yaml`](blueprints/v15_fallback_watchdog.yaml) | Home Assistant (automation) | V15 (disabled, misconfigured, removed) |

**Staggering** – the inner layer acts first, outer layers only if inner ones failed; a random extra window prevents
simultaneous actions. Example: V15 maximum off time 30 min → Tasmota 40 min (+0…5) → blueprint 50 min (+0…5).

### Tasmota script (layer 1)
- Requires Tasmota with Berry (ESP32 builds such as `tasmota32`); ESP8266 has no Berry.
- Adjust the values at the top (`MAX_OFF_MIN`, `JITTER_MIN`, `CHECK_S`, `RELAY`), copy the file as `/autoexec.be` to
  the plug's file system (Console → Manage File system), restart the plug. Also recommended: `PowerOnState 1`.
- Set the time: `V15WatchdogMaxOff <minutes>` (0 = watchdog off, max. 1440), stored permanently. V15 can set it in the
  form of the load; `MAX_OFF_MIN` only applies until a value is stored.
- Commands: `V15WatchdogStatus`; `V15WatchdogPause <minutes>` for intentional off periods (defrosting, cleaning;
  max. 1440, expires by itself and on every restart); `V15WatchdogPause 0` ends the pause.
- Uptime based (no NTP or Wi-Fi needed, wrap-around safe), polls the relay itself and retries until it is on.
- Field test: Tasmota 15.0.1 (ESP32-C3), relay switched off manually → on again after 2 min + random window (164 s).
- Protect the plug's web UI with a password (`WebPassword`).

### Blueprint (layer 2)
- Import the blueprint and create one automation per switch: switch, maximum off time, random window, notification
  if switching on is not confirmed.
- Also checks every 5 minutes and at Home Assistant start; retries until confirmed. After a Home Assistant restart
  the off time is counted from the restart.
- Runtime tests: `qa_ha/test_fallback_blueprint.py`.

Zigbee plugs cannot be reached without Home Assistant (coordinator) – use Wi-Fi plugs for layer 1 and external watchdogs.
