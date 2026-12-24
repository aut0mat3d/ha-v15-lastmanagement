## Unreleased – 3b: Lastarten, Zeiten und Energiekonto je Verbraucher / Load types, times and energy account per load

Work in progress on branch `feature/3b-load-types`.

- **Verbraucher-Maske:** Anlegen in zwei Seiten (Schalter/Lastart, danach Leistungen, Zeiten, Rückfallebene), Bearbeiten auf einer Seite. Es erscheinen nur Felder, die zur Lastart und zum Gerät passen.
  Alle neuen Angaben sind optional.
- **Load form:** adding takes two pages (switch/load type, then power, times, fallback), editing one page. Only fields that fit the load type and the device are shown.
  All new settings are optional.

- **Lernen (Leistungssensor):** Laufleistung (Median, p95) und Nachholleistung nach dem Wiedereinschalten werden aus dem Leistungssensor gelernt, passiv und auch im Probelauf.
  Speicher (Powerstation, USV) bleiben beim Nachladen in ihrer Nachholphase, bis sie wieder voll sind; Kühlgeräte beenden sie, wenn der Verdichter stoppt.
  Bis ein Wert gelernt ist, gilt die Eingabe – beim Wiedereinschalten der höhere Wert aus Eingabe und höchster Messung.
  Ein Verbraucher mit „durch Messung ersetzen“, aber ohne Eingabe und ohne gelernten Wert, wird weder abgeworfen noch wieder eingeschaltet (Lernphase).
- **Learning (power sensor):** running power (median, p95) and the catch-up power after switching back on are learned from the power sensor, passively and also in trial mode.
  Storages (power station, UPS) stay in their catch-up phase while recharging until full; fridges end it when the compressor stops.
  Until a value is learned the entry applies – for switching back on the higher of entry and highest measurement.
  A load set to "replace by measurement" without an entry and without a learned value is neither shed nor switched back on (learning phase).
- **Behoben:** Nach dem Wiedereinschalten wurden die Rückfall-Timer der Tasmota-Dose geleert, aber fälschlich als „nicht gestoppt“ gemeldet (Tasmota antwortet direkt nach dem Schalten doppelt).
  Die Mindest-Einschaltzeit beginnt jetzt nach jedem Abwurf neu, auch wenn er kürzer als 60 s war.
- **Fixed:** after switching back on, the fallback timers of a Tasmota plug were cleared but wrongly reported as "not stopped" (Tasmota answers twice right after switching).
  The minimum on time now restarts after every shed, even one shorter than 60 s.
- **Zeiten und Grenzen je Verbraucher:** Mindest-Ein, maximale Anforderungen je Tag, Tageskontingent (einfach: Stunden, nachholend: Wh), Zähler ab Mitternacht.
  Ist das maximale Aus, das Kontingent oder die maximal nutzbare Energie erreicht, schaltet V15 den Verbraucher in der Betriebsart Aktiv wieder ein – standardmäßig erst, wenn die Viertelstunde genug Reserve hat („Lastabwurf hat Vorrang“). Nur wer das Häkchen beim Verbraucher entfernt, lässt auch über der Grenze einschalten.
- **Times and limits per load:** minimum on time, maximum requests per day, daily quota (simple: hours, deferrable: Wh), counters restart at midnight.
  When the maximum off time, the quota or the maximum usable energy is reached, V15 switches the load on again in Active mode – by default only once the quarter-hour has enough reserve ("Load shedding has priority"). Only unchecking this per load allows switching on above the limit.
- **Mindestleistung zum Abwerfen je Verbraucher (optional):** V15 wirft ihn nur ab, wenn er gerade mindestens so viel zieht, sonst kommt der nächste an die Reihe. Leer = gemeinsame Abschaltschwelle wie bisher.
  Grund: Jedes harte Abschalten kann ein Gerät je nach Bauart und Firmware belasten (Speichern bei Spannungsabfall, Wiederanlauf von Motoren und Pumpen). Es soll sich also lohnen.
  Beispiel aus dem Praxistest: Ein Geschirrspüler ist mit 2 kW eingetragen, zieht beim Umwälzen aber nur 60 W. Kühlgeräte sind dagegen schon mit 60–100 W sinnvoll, ein gemeinsamer Wert passt daher nicht.
- **Minimum power for shedding per load (optional):** V15 sheds it only while it draws at least this much right now, otherwise the next load is used. Empty = common threshold as before.
  Reason: every hard switch-off can stress a device depending on design and firmware (saving state when the voltage drops, motors and pumps starting again). It should be worth it.
  Example from the field test: a dishwasher is entered with 2 kW but draws only 60 W while circulating. Fridges, however, are worth shedding at 60–100 W, so one common value does not fit.
- **Wiedereinschalten:** Solange die Nachholleistung nicht gelernt ist und „Leistung Wiedereinschalten“ leer ist, gilt mindestens die eingetragene Leistung Abwerfen. Bisher zählte allein die höchste Messung, bei einem gerade umwälzenden Geschirrspüler also 60 W statt 2 kW.
- **Switching back on:** while the catch-up power is not learned and "restore power" is empty, at least the entered shedding power applies. Before, only the highest measurement counted – 60 W instead of 2 kW for a dishwasher that was just circulating.
- **Energiekonto (nachholende Verbraucher):** fehlende Energie eines Speichers – wächst, solange er aus ist, sinkt beim Nachladen um die gemessene Leistung über Grundniveau × (1 − Ladeverlust), ist 0, wenn er wieder voll ist.
  Die maximal nutzbare Energie gilt gegen das Konto; abwerfbar, solange Platz für das Mindest-Aus bleibt (nicht erst, wenn voll). Der gemessene Ladeverlust (Mittel der letzten 3 vollen Ladungen) ersetzt die Eingabe.
- **Energy account (deferrable loads):** the energy a storage lacks – grows while it is off, shrinks while recharging by the measured power above its running level × (1 − charging losses), 0 when full again.
  The maximum usable energy applies to the account; the storage may be shed while there is room for its minimum off time (it need not be full). The measured charging losses (mean of the last 3 full charges) replace the entry.
- **Prognose wählbar:** aktuelle Leistung (Standard, wie bisher) oder Trend (Mittelwert der letzten 3 Minuten) für Verbraucher mit Schalter. Der Trend schaltet seltener unnötig ab, warnt bei plötzlichem Anstieg aber später.
  Beide Prognosen laufen immer mit: zwei neue Sensoren, dazu je abgeschlossener Viertelstunde der Zeitpunkt der ersten Warnung (`first_warning_s`). Wallbox (evcc), Home Connect und PV-Start rechnen weiter mit der aktuellen Leistung.
- **Selectable forecast:** current power (default, as before) or trend (average of the last 3 minutes) for loads with a switch. The trend causes fewer unnecessary switch-offs but warns later after a sudden rise.
  Both forecasts always run: two new sensors, plus the time of the first warning for each finished quarter-hour (`first_warning_s`). Wallbox (evcc), Home Connect and PV start keep using the current power.
- **Rückfallebene am Gerät (Tasmota, über MQTT):** Vor dem Abschalten startet V15 in der Steckdose zwei Zeitgeber: eine Erlaubnis von 10 Minuten, die V15 laufend erneuert, und das maximale Aus als feste Grenze.
  Fallen Home Assistant oder das Netzwerk aus, schaltet die Steckdose selbst wieder ein. Von Hand Ausgeschaltetes bleibt aus. Bestätigt die Steckdose die Zeitgeber nicht, wird nicht abgeschaltet.
  V15 nutzt nur einen freien Regelplatz und freie Zeitgeber; eigene Regeln bleiben unverändert. Shelly ist noch nicht umgesetzt und wird deshalb nicht angeboten – Tester gesucht: `docs/SHELLY_FALLBACK_TESTS.md`.
- **Device fallback (Tasmota, via MQTT):** before switching off, V15 starts two timers in the plug: a permission of 10 minutes that V15 keeps renewing, and the maximum off time as a fixed limit.
  If Home Assistant or the network fails, the plug switches on by itself. A load switched off by hand stays off. If the plug does not confirm the timers, the load is not switched off.
  V15 only uses a free rule slot and free timers; your own rules stay unchanged. Shelly is not built yet and therefore not offered – testers wanted: `docs/SHELLY_FALLBACK_TESTS.md`.
- **Aus und Probelauf schalten nichts:** V15 schaltet dann weder ein noch aus und erneuert auch die Erlaubnis am Gerät nicht. Ein bereits abgeworfener Verbraucher mit Rückfallebene schaltet nach spätestens 10 Minuten selbst ein.
  Ohne Rückfallebene bleibt er aus, bis ihn jemand einschaltet; der Status der Wiedereinschaltung nennt ihn. Ausnahme je Verbraucher, standardmäßig aus: „Auch in Aus und Probelauf wieder einschalten“ (bei erreichter eigener Grenze, nie in der Demo).
- **Off and Trial switch nothing:** V15 then switches neither on nor off and does not renew the permission on the device either. A load already shed switches on by itself after 10 minutes at the latest if it has a device fallback.
  Without one it stays off until somebody switches it on; the restoration status names it. Exception per load, off by default: "Switch on again in Off and Trial, too" (when its own limit is reached, never in demo).
- **„Unkritisch“** muss bei Verbrauchern ohne Rückfallebene am Gerät bewusst angehakt werden, es ist nicht vorausgewählt; der Hilfetext nennt das Risiko. Die Bedeutung leerer Felder steht jetzt beim jeweiligen Feld.
- **"Non-critical"** has to be checked deliberately for loads without device fallback, it is not preselected; the help text names the risk. What an empty field means is now explained at each field.
- **Prüfung der Steckdose:** Regeln, Zeitschaltuhren, PulseTime, PowerOnState und Skripte, die V15 stören können, erscheinen unter „Reparaturen“ mit Link zum Gerät; ebenso fehlender Regelplatz und Verbraucher, die mehrfach von anderer Stelle eingeschaltet werden.
- **Plug check:** rules, timers, PulseTime, PowerOnState and scripts that may interfere with V15 appear under "Repairs" with a link to the device; so do a missing rule slot and loads repeatedly switched on by something else.
- **Wächter-Skript je Verbraucher einstellbar** (0 = aus), wenn `v15_watchdog.be` auf der Steckdose läuft.
- **Watchdog script settable per load** (0 = off) if `v15_watchdog.be` runs on the plug.
- Diagnose: Sensor „V15 Verbraucher in Lernphase“ mit den geltenden Werten, ihrer Herkunft, Sperrgründen, Zählern und Konto je Verbraucher.
- Diagnostics: sensor "V15 loads in learning phase" with the values in use, their source, blocking reasons, counters and account per load.

### Mindest-Ausschaltzeit je Verbraucher (Migration 1.2 → 1.3) / Minimum off time per load

**Was sich ändert:** Die bisher allgemeine „Mindestausschaltdauer je Verbraucher“ wird bei der Aktualisierung automatisch in jeden bestehenden Verbraucher übernommen (Sekunden → Minuten, aufgerundet; 180 s → 3 min).
Der allgemeine Wert bleibt erhalten und heißt jetzt „Mindestpause Home Connect“.

**Warum:**
- Die Mindest-Ausschaltzeit ist eine Eigenschaft des Geräts: Ein Kühlgerät braucht eine Ruhezeit für den Verdichter, eine Powerstation kaum. Mit 3b lässt sie sich je Verbraucher einstellen.
- Ein allgemeiner Wert daneben wäre eine Doppelung und würde die Frage aufwerfen, welcher von beiden gilt. Deshalb gibt es für Schalter-Verbraucher nur noch den Wert im Verbraucher.
- **Am Verhalten ändert sich nichts:** Jeder bestehende Verbraucher bekommt genau den Wert, der bisher allgemein galt.
- Home-Connect-Geräte sind (noch) keine eigenen Verbraucher-Einträge. Für sie gilt der allgemeine Wert deshalb unverändert weiter, nur unter einem eindeutigen Namen.

**Neue Verbraucher:** leer = 5 Minuten (Vorschlag, eine übliche Ruhezeit für Verdichter), 0 = keine.
**Zurück:** Eine ältere Version liest weiterhin den allgemeinen Wert, der erhalten bleibt. Wie bei jeder Aktualisierung empfiehlt sich vorher eine Sicherung.

**What changes:** On update, the former general "minimum off time per load" is copied into every existing load (seconds → minutes, rounded up; 180 s → 3 min).
The general value is kept and is now called "Minimum pause Home Connect".

**Why:**
- The minimum off time is a property of the device: a fridge needs a compressor rest, a power station hardly any. With 3b it can be set per load.
- A general value next to it would duplicate it and raise the question which one applies. Switch loads therefore only use their own value.
- **Behaviour does not change:** every existing load gets exactly the value that applied before.
- Home Connect appliances are not load entries (yet), so the general value keeps applying to them unchanged, under a clear name.

**New loads:** empty = 5 minutes (a proposal, a common compressor rest), 0 = none.
**Going back:** an older version still reads the general value, which is kept. As with every update, a backup beforehand is recommended.

## Unreleased – Verbraucher als Untereinträge / Loads as config subentries

- Each shed load is a separate config subentry ("Load") with switch, priority (1 = shed first), optional power sensor and power when shedding. Existing entries are migrated automatically (1.1 → 1.2): list order becomes priority 1…n, restoration watts and power sensors move into the loads, options take precedence over data as before, all other settings are kept. Control logic unchanged.
- Jeder abwerfbare Verbraucher ist ein eigener Untereintrag („Verbraucher“) mit Schalter, Priorität (1 = wird zuerst abgeworfen), optionalem Leistungssensor und Leistung Abwerfen. Bestehende Einträge werden automatisch migriert (1.1 → 1.2): Listenreihenfolge wird Priorität 1…n, Leistungen und Leistungssensoren wandern in die Verbraucher, Optionen haben wie bisher Vorrang vor den Daten, alle übrigen Einstellungen bleiben erhalten. Regellogik unverändert.
- Load titles show priority, power and sensor (`2 · Fridge · 60 W · 📈`); Home Assistant sorts the list by title, so it appears in shedding order. A name given via "Rename" is kept. Equal priorities are ordered alphabetically by name, as listed.
- Titel zeigen Priorität, Leistung und Sensor; Home Assistant sortiert die Liste nach Titel, also in Abwurfreihenfolge. Ein über „Umbenennen“ vergebener Name bleibt erhalten. Gleiche Prioritäten werden alphabetisch nach Name abgearbeitet, wie in der Liste.
- "Configure" opens a menu: settings (previous form without the switch list) and load priorities (overview table, all priorities on one page).
- „Konfigurieren“ öffnet ein Menü: Einstellungen (bisheriges Formular ohne Schalterliste) und Prioritäten der Verbraucher (Übersicht, alle Prioritäten auf einer Seite).

## 0.4.2 (2026-12-11) – Viertelstundenwerte und Abwurfpotenzial / Quarter-hour and shedding diagnostics

- Read-only sensors for required remaining-quarter import reduction, measured switch shedding potential and their balance. Separate unknown loads and configured maximum restoration watts; no evcc or Home Connect double counting, no changes to control decisions.
- Rein informative Sensoren für benötigte Leistungsreduktion in der Restviertelstunde, gemessenes Schalter-Abwurfpotenzial und Differenz. Unbekannte Lasten und konfigurierte Maximalleistungen separat, keine Summierung von evcc/Home Connect, keine Änderung der Regellogik.
- Read-only last completed quarter-hour grid-import power sensor with timestamps, measurement coverage and energy attributes; independent of the cost preview, no changes to control logic.
- Rein informativer Sensor für den Netzbezug der letzten abgeschlossenen Viertelstunde mit Zeitstempeln, Messabdeckung und Energieattribut; unabhängig von der Entgelt-Vorschau, keine Änderung der Regellogik.
- Grid-capacity charge estimates (`monetary`) no longer use the `measurement` state class, which Home Assistant reports as invalid. The observed monthly peak (kW) keeps `measurement`. Existing long-term statistics of the two EUR sensors are no longer continued; Home Assistant may offer to delete them under Developer tools → Statistics.
- Die Entgelt-Schätzungen (`monetary`) verwenden nicht mehr die von Home Assistant als ungültig gemeldete Zustandsklasse `measurement`. Die Monatsspitze (kW) behält `measurement`. Bisherige Langzeitstatistiken der beiden EUR-Sensoren werden nicht fortgeführt; Home Assistant bietet ggf. unter Entwicklerwerkzeuge → Statistiken das Löschen an.

## 0.4.1 (2026-12-05) – Home Connect

- Home Connect pause/resume, PV-optimized dishwasher start and program timing are regular optional features. Activation requirements, device compatibility checks and safety limitations remain unchanged.
- Home-Connect-Pause/Fortsetzung, PV-optimierter Geschirrspülerstart und Programmzeiten sind reguläre optionale Funktionen. Freigaben, Gerätekompatibilität und Sicherheitsgrenzen bleiben unverändert.
- Authorized dishwasher cycles remain eligible after the PV deadline and across midnight in the same HA runtime; no forced next-day preview.
- Optional same-device standby wake-up with confirmation and renewed safety checks; manual starts consume authorization.
- Freigegebene Spülgänge bleiben nach der PV-Frist und über Mitternacht startberechtigt. Standby-Einschaltung mit erneuter Sicherheitsprüfung, manuelle Starts verbrauchen die Freigabe.

## 0.4.0 (2026-12-02) – Verbrauchsmessende Schalter / Metered load selection

- Optional, manufacturer-independent dynamic shedding of explicitly approved switches with active-power sensors (e.g. Shelly, Tasmota).
- Explicit sensor-to-switch mapping, with suggestions only for unambiguous same-device matches.
- Configurable standby threshold (default 10 W) and W/kW normalization. Fresh, valid readings at or below the threshold skip that switch; missing, invalid or stale readings retain static selection.
- Existing shedding priorities, conservative restoration estimates, and restart safety policies remain unchanged.
- The new feature is opt-in and experimental pending documented physical validation. Use simulation first and only approved non-critical loads.
- German/English configuration and documentation. Direct go-e and Victron integrations are not included.
- Regular release; the publication workflow requires Python, Hassfest, HACS and isolated Home Assistant runtime checks.

## 0.3.6 (2026-11-19)

- Experimental optional Home Connect PauseProgram/ResumeProgram support through existing Home Assistant entities.
- Confirmed pause ownership and cautious restoration using conservative power, stable reserve and minimum downtime.
- Preserve existing evcc controller and existing switch-load behavior from 0.3.5.
- No guaranteed peak limiting via Home Connect cloud; no automatic recovery after restart.

# Versionshistorie

## 0.3.5 – Erstes reguläres Release (2026-11-13)

- Erste reguläre, nicht als Prerelease gekennzeichnete Veröffentlichung von V15 Lastmanagement. Version 0.3.5 basiert funktional auf Beta 5 (`0.3.5b5`).
- **Regulärer Funktionsumfang:** Überwachung fester 15-Minuten-Zeitfenster, Netzbezug und Leistungsprognose, konservatives Restbudget, priorisierte Abschaltung konfigurierter unkritischer Verbraucher, optionale sichere Wiedereinschaltung selbst abgeschalteter Verbraucher, Diagnose und Probelauf.
- **Experimentell, weiterhin nur als Pilot:** optionale evcc-Ladestromsteuerung samt Ladepause und Wiederaufnahme. Separat einzurichten und ausdrücklich zu aktivieren. Bislang mit virtuellen Home-Assistant-/evcc-Entitäten, **nicht mit realer evcc-/Wallbox-/Fahrzeughardware** getestet. Keine Freigabe für ungeprüften produktiven Betrieb.
- Für die bisherige Beta 5: 63 Logiktests und 14 Home-Assistant-Integrationstests sowie acht virtuelle Docker-Praxisszenarien erfolgreich. Die Release-Prüfungen werden für 0.3.5 erneut ausgeführt.
- Installations- und Updatehinweise für den **Home Assistant Marketplace** aktualisiert. Für 0.3.5 ist keine Aktivierung der Pre-release-Option notwendig.
- Bestehende Konfigurationen und Entitätskennungen bleiben erhalten. Keine automatischen Last- oder evcc-Steuerfreigaben nach Neustart/Reload.
- **Sicherheitsgrenze:** V15 ist keine geeichte oder garantierte Viertelstunden-Spitzenleistungsbegrenzung. Vorsicht bei Messwertqualität, Netzverzögerungen, Konfigurationsfehlern und kritischen Lasten.

## 0.3.5b5 – Beta 5: optionale evcc-Ladestromsteuerung (2026-11-12)

- **Neu:** Optionale Anbindung an die bestehenden evcc-Entitäten von Home Assistant mit separatem Einrichtungsdialog, eigener ausdrücklicher Steuerfreigabe und Zielstromsensor.
- Automatische Anpassung des maximalen Ladestroms anhand des konservativen Viertelstundenbudgets. Stromsenkung unmittelbar, Erhöhung stufenweise nach stabiler Leistungsreserve.
- **Optional:** Ladepause unterhalb der dreiphasigen Mindestladeleistung und kontrollierte Wiederaufnahme (erst auf 6 A begrenzen, danach nach `smart` schalten).
- Sicherheitsmechanismen gegen veraltete/unvollständige Messwerte, ausbleibende Servicebestätigung, Änderungen durch externe Automationen oder manuelle Eingriffe sowie ungewollte Wiederaufnahme nach Reload.
- Bestehende Abschalt- und Wiedereinschaltfunktionen bleiben erhalten. evcc-Funktion muss bewusst eingerichtet und nach jedem Neustart/Reload erneut aktiviert werden.
- Deutsche und englische Beschriftungen und Hilfetexte für die neuen Optionen.
- **Tests:** 63 Logiktests und 14 Home-Assistant-Integrationstests in GitHub Actions bestanden. Zusätzlich acht interaktive Szenarien in separater Docker-HA-Instanz mit virtueller Wallbox erfolgreich geprüft, inklusive Ladepause, Neustart der Integration und externer Eingriffe.
- **Einschränkung:** Noch kein Test der tatsächlichen evcc-Netzwerkkommunikation oder einer echten Wallbox. Pilot/Prerelease, nicht für ungeprüften produktiven Betrieb.
- Installationshinweise für Home Assistant 2026.11 über den integrierten Marketplace aktualisiert.

## 0.3.5b4 – Beta 4: Deutschsprachige Einstellungen und Hilfetexte (2026-11-10)

- Einheitliche deutsche und englische Bezeichnungen für die Abschalt- und Wiedereinschaltoptionen.
- Erläuterungen direkt an allen Feldern der Erstkonfiguration und der Optionen (`data_description`).
- Zweiter Dialog mit Hinweis auf Watt, maximal zu erwartende Geräteleistung und mögliche Einschaltspitzen. Die ausgewählten Schalter werden im Beschreibungstext genannt.
- Übersetzungen unter `translations/de.json` und `translations/en.json` vollständig abgestimmt; `strings.json` als englische Quellvorlage.
- Keine Änderungen an der Abschalt-/Rückschaltlogik und den bestehenden Entitätskennungen.

## 0.3.5b3 – Beta 3: automatische Wiedereinschaltung (2026-11-05)

- **Optionale Rückschaltung:** V15 darf von ihm selbst abgeschaltete und bestätigt ausgeschaltete Schalter wieder einschalten, wenn die prognostizierte Viertelstundenlast und das begrenzte Restbudget dafür Raum lassen.
- Leistungsaufnahme **je Schalter** über einen zusätzlichen Schritt des Konfigurationsdialogs einstellbar.
- Konfigurierbare Mindestausschaltdauer, Dauer stabiler Leistungsreserve und zusätzlicher Watt-Puffer.
- Kein automatischer Einschaltvorgang innerhalb der letzten 90 Sekunden einer Viertelstunde.
- Nur ein Schalter gleichzeitig, Rückschaltung in umgekehrter Abschaltreihenfolge; nach jeder Rückschaltung mindestens 60 s Abstand.
- Keine Rückschaltung bei ungültigen Messwerten, fehlender Messabdeckung, Demo oder Probelauf; kein Einschalten fremd/manuell ausgeschalteter Geräte.
- Sicherheitsverhalten: Nach Neustart, Update oder Konfigurations-Reload wird die Live-Steuerung deaktiviert und die bisherige Abschalthistorie nicht rekonstruiert.
- Neuer Sensor „V15 Verwaltete Abschaltungen“; Diagnose um Rückschaltstatus erweitert. Alle früheren `unique_id` bleiben bestehen.
- Zusätzliche Unit-Tests für Rückschaltbedingungen und simulierte Schalterereignisse.
- Die automatische Rückschaltung ist **nicht** in Home Assistant praktisch verifiziert. Weiterhin öffentliche Beta, keine abrechnungsgenaue Leistungsbegrenzung.

## 0.3.5b2 – GitHub-Metadaten-Korrekturen (2026-11-04)

- Integration Manifest für HACS- und Hassfest-Prüfung korrekt sortiert und Repository-Links/Codeowner ergänzt.
- Regelungslogik unverändert gegenüber Beta 1.

## 0.3.5b1 – öffentliche Beta-Vorlage (2026-11-04)

- Projektstruktur für HACS und GitHub, Branding und Tests ergänzt.
- Viertelstunden- und Abschaltlogik aus 0.3.4 übernommen.

## 0.3.4

- Restbudget auf Grenzwert abzüglich Reserve begrenzt; Ausgabe bei ungenügender Messabdeckung unterdrückt.
