# Shelly: Rückfallebene am Gerät – Tester gesucht / Device fallback – testers wanted

[**Deutsch**](#deutsch) · [**English**](#english)

## Deutsch

**Stand:** nicht umgesetzt und nicht getestet. V15 bietet die Rückfallebene am Gerät derzeit nur für Tasmota an.
Für Shelly fehlt uns ein Gerät. Wer eines hat, kann mit den Tests unten helfen.

**Ziel:** Fällt Home Assistant, V15 oder das Netzwerk aus, während ein Verbraucher abgeworfen ist, schaltet das Gerät
nach höchstens 10 Minuten selbst wieder ein. Von Hand Ausgeschaltetes bleibt aus.

**Idee (ab Gen2, nach Shelly-Dokumentation):** Abschalten mit Zeitgeber über RPC:
`http://<IP>/rpc/Switch.Set?id=0&on=false&toggle_after=600`. V15 müsste den Befehl laufend wiederholen.

**Bitte nur mit einer unkritischen Last testen** (Lampe, kein Kühlgerät) und zuerst mit kurzer Zeit, z. B. `toggle_after=60`.

| # | Test | Erwartet | Ergebnis |
|---|---|---|---|
| 1 | Einmal mit `toggle_after=60` ausschalten | nach 60 s von selbst ein | |
| 2 | Wie 1, nach 40 s denselben Befehl wiederholen | Zeit beginnt neu, ein erst nach insgesamt ≈ 100 s; Relais klackt beim Wiederholen nicht | |
| 3 | `Switch.GetStatus?id=0` während des Ablaufs | `timer_started_at` und `timer_duration` vorhanden (Bestätigung für V15) | |
| 4 | Während des Ablaufs von Hand ein- und wieder ausschalten (Taste, danach App/HA) | bleibt aus, alter Zeitgeber wirkt nicht nach | |
| 5 | Ohne `toggle_after` in HA ausschalten | bleibt aus | |
| 6 | Wie 1, dann WLAN trennen | schaltet trotzdem ein | |
| 7 | Wie 1, dann Strom kurz trennen | welche Einstellung „Zustand nach Stromausfall“ führt sicher zu ein? | |
| 8 | „Auto ein“/„Auto aus“ am Gerät aktiv, dann Test 1 | welcher Zeitgeber gewinnt? | |
| 9 | Mit gesetztem Gerätepasswort | kann Home Assistant den Befehl weiterhin senden? Auf welchem Weg? | |
| 10 | HA-Zustand während Test 1 und 2 | Schalter zeigt aus/ein ohne Verzögerung richtig an | |

**Noch offen im Entwurf:** Tasmota hat zusätzlich einen zweiten Zeitgeber als feste Grenze (maximales Aus). Bei Shelly
gibt es je Ausgang nur einen; die feste Grenze bräuchte ein Skript auf dem Gerät oder entfällt.

**Bitte angeben:** Modell, Generation, Firmware, HA-Version, Ergebnis je Test.

## English

**Status:** not implemented, not tested. V15 currently offers the device fallback for Tasmota only. We have no Shelly
device; if you have one, the tests below would help.

**Goal:** if Home Assistant, V15 or the network fails while a load is shed, the device switches on by itself after at
most 10 minutes. A load switched off by hand stays off.

**Idea (Gen2 and later, according to the Shelly documentation):** switch off with a timer via RPC:
`http://<IP>/rpc/Switch.Set?id=0&on=false&toggle_after=600`. V15 would have to repeat the command regularly.

**Please test with a non-critical load only** (a lamp, not a fridge), first with a short time, e.g. `toggle_after=60`.

| # | Test | Expected | Result |
|---|---|---|---|
| 1 | Switch off once with `toggle_after=60` | on by itself after 60 s | |
| 2 | As 1, repeat the same command after 40 s | time starts again, on only after ≈ 100 s in total; the relay does not click on repeating | |
| 3 | `Switch.GetStatus?id=0` while running | `timer_started_at` and `timer_duration` present (confirmation for V15) | |
| 4 | While running, switch on and off again by hand (button, then app/HA) | stays off, the old timer has no effect | |
| 5 | Switch off in HA without `toggle_after` | stays off | |
| 6 | As 1, then disconnect Wi-Fi | still switches on | |
| 7 | As 1, then briefly cut the power | which power-on setting reliably leads to on? | |
| 8 | Auto on / auto off active on the device, then test 1 | which timer wins? | |
| 9 | With a device password set | can Home Assistant still send the command, and how? | |
| 10 | HA state during tests 1 and 2 | the switch shows off/on correctly without delay | |

**Open in the design:** Tasmota also has a second timer as a fixed limit (maximum off time). Shelly has one timer per
output; the fixed limit would need a script on the device or be left out.

**Please report:** model, generation, firmware, HA version, result of each test.
