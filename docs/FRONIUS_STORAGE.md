# Fronius GEN24: Speicher steuern / Controlling the battery

[**Deutsch**](#deutsch) · [**English**](#english)

## Deutsch

**Stand:** gemessen am 2026-12-22 an einem Gerät (Symo GEN24 mit Fronius Reserva, Home Assistant 2026.11, Core-Integration
`fronius` über Modbus). V15 steuert den Speicher noch nicht. Andere Geräte und Firmware-Stände können abweichen.

### Zwei Reserven, die höhere gilt

Es gibt zwei getrennte Werte, bis zu denen der Speicher höchstens entladen wird:

- **Weboberfläche des Wechselrichters:** Reserve (Notstrom)
- **Home Assistant / Modbus:** „Mindestreserve der Batterie“ (SunSpec-Modell 124, `MinRsvPct`)

Home Assistant zeigt nur seinen eigenen Wert. Ist der andere höher, scheint die Einstellung nichts zu bewirken.

| Weboberfläche | Home Assistant | Ladestand | Beobachtet |
|---|---|---|---|
| 85 % | 78 % | 85 % | keine Entladung |
| 85 % | 70 % | 85 % | keine Entladung (2,5 min) |
| 85 % | 90 % | 85 % | lädt nach spätestens 15 s mit 500 W aus dem Netz |
| 30 % | 80 % | 85 % | entlädt normal |

**Empfehlung:** Reserve in der Weboberfläche einmal als Sicherheitsboden niedrig einstellen, im Betrieb nur den Modbus-Wert ändern.

Unter der Reserve lädt der Wechselrichter mit 500 W nach, sofern Laden aus dem Netz erlaubt ist.

### Ladeleistung aus dem Netz einstellen

Ein **negativer Grenzwert für die Entladeleistung** erzwingt das Laden mit dieser Leistung. Er wirkt erst, wenn der
Schalter „Begrenzung der Entladeleistung“ eingeschaltet ist.

| Grenzwert Entladeleistung | Schalter | Batterieleistung |
|---|---|---|
| −8 % | aus | keine Wirkung |
| −8 % | ein | lädt mit 1454 W, nach spätestens 15 s |
| −4 % | ein | lädt mit 713–726 W, nach spätestens 15 s |
| – | wieder aus | nach spätestens 15 s Normalbetrieb |

Die Prozentwerte beziehen sich auf `WChaMax`, hier 18 176 W (1 % ≈ 182 W). Der Wert ist je Anlage verschieden und muss
ausgelesen werden. Das Nachladen auf die Reserve mit 500 W ist davon unabhängig.

### Wann endet das erzwungene Laden?

- **Nicht an der Reserve:** Es lief bei 85 % weiter, obwohl die Reserve auf 80 % stand.
- **Nicht bei voller Batterie:** Bei angezeigten 99,9 % lief es 6 min lang mit der eingestellten Leistung (−4 %, rund 715 W) weiter, bis
  zum Abschalten. Ob es später von selbst geendet hätte, ist nicht gemessen.
- **Mit der Rückfallzeit:** Bei 30 s endete es nach höchstens 46 s, bei 90 s nach 90 bis 105 s. Home Assistant hat währenddessen etwa
  jede Minute weiter gelesen. Das hat die Zeit nicht verlängert. Danach ist nur die Begrenzung ausgeschaltet, der Grenzwert selbst bleibt stehen.

Weitere Beobachtungen:

- **Ladestand nahe voll ungenau:** Beim Laden mit 2545 W stieg die Anzeige ab 96 % in 20 min nur auf 96,8 % und sprang nach dem
  Wechsel auf 500 W innerhalb einer Minute auf 99,9 %.
- **Reserve 100 %:** Auch bei angezeigten 99,9 % lädt der Wechselrichter zunächst mit 500 W weiter (mindestens 9 min beobachtet).
- **Grenzwert für die Ladeleistung:** 1 % (182 W) hat das Nachladen auf die Reserve nicht verringert, es blieb bei 500 W.

### Folgen für eine Anbindung an V15

- **Erzwungenes Laden selbst beenden:** Ziel-Ladestand und Höchstdauer überwachen, nicht auf den Wechselrichter verlassen. Wegen der ungenauen
  Anzeige nahe voll nicht auf exakt 100 % warten.

- Beide Reserven berücksichtigen: Meldet der Speicher trotz freier Energie keine Entladung, auf die Reserve in der Weboberfläche hinweisen.
- **Rückfallzeit nutzen** (`InOutWRte_RvrtTms`, in der Integration „auto revert“). Ohne sie bleibt ein erzwungenes Laden
  bestehen, wenn Home Assistant ausfällt. Für die Mindestreserve gibt es diese Rückfallzeit in der Integration nicht.
- Netzladung zählt zum Netzbezug und kann selbst eine Spitze verursachen, auch das Nachladen mit 500 W.

### Noch offen

- Endet das erzwungene Laden bei voller Batterie nach längerer Zeit doch von selbst?
- Bleibt der Modbus-Wert nach einem Neustart des Wechselrichters erhalten? Verträgt das Gerät häufiges Schreiben?
- Verlängert erneutes Schreiben die Rückfallzeit? Das wäre für einen Dauerbetrieb nötig.

## English

**Status:** measured on 2026-12-22 on one device (Symo GEN24 with Fronius Reserva, Home Assistant 2026.11, core integration
`fronius` over Modbus). V15 does not control the battery yet. Other devices and firmware versions may differ.

### Two reserves, the higher one applies

Two separate values limit how far the battery is discharged:

- **Inverter web interface:** reserve (backup power)
- **Home Assistant / Modbus:** minimum reserve (SunSpec model 124, `MinRsvPct`)

Home Assistant only shows its own value. If the other one is higher, the setting seems to do nothing.

| Web interface | Home Assistant | State of charge | Observed |
|---|---|---|---|
| 85 % | 78 % | 85 % | no discharge |
| 85 % | 70 % | 85 % | no discharge (2.5 min) |
| 85 % | 90 % | 85 % | charges from the grid with 500 W within 15 s |
| 30 % | 80 % | 85 % | discharges normally |

**Recommendation:** set the reserve in the web interface once, low, as a safety floor, and only change the Modbus value in operation.

Below the reserve the inverter recharges with 500 W, provided charging from the grid is allowed.

### Setting the charging power from the grid

A **negative discharge power limit** forces charging with that power. It only takes effect while the switch for the
discharge limit is on.

| Discharge limit | Switch | Battery power |
|---|---|---|
| −8 % | off | no effect |
| −8 % | on | charges with 1454 W within 15 s |
| −4 % | on | charges with 713–726 W within 15 s |
| – | off again | normal operation within 15 s |

The percentages refer to `WChaMax`, here 18,176 W (1 % ≈ 182 W). The value differs between systems and has to be read
from the device. Recharging to the reserve with 500 W is independent of it.

### When does forced charging end?

- **Not at the reserve:** it continued at 85 % although the reserve was set to 80 %.
- **Not when the battery is full:** at a displayed 99.9 % it continued for 6 min with the configured power (−4 %, about 715 W) until
  it was switched off. Whether it would have ended by itself later was not measured.
- **With the revert time:** with 30 s it ended after 46 s at most, with 90 s after 90 to 105 s. Home Assistant kept reading about once
  a minute meanwhile. This did not extend the time. Afterwards only the limit is switched off, the limit value itself remains.

Further observations:

- **State of charge inaccurate near full:** while charging with 2545 W the display only rose from 96 % to 96.8 % in 20 min, and
  jumped to 99.9 % within a minute after changing to 500 W.
- **Reserve 100 %:** even at a displayed 99.9 % the inverter keeps charging with 500 W at first (observed for at least 9 min).
- **Charge power limit:** 1 % (182 W) did not reduce the recharge to the reserve, it stayed at 500 W.

### Consequences for a V15 connection

- **End forced charging actively:** monitor a target state of charge and a maximum duration, do not rely on the inverter. Do not
  wait for exactly 100 %, because the display is inaccurate near full.

- Consider both reserves: if the battery does not discharge although energy is available, point to the reserve in the web interface.
- **Use the revert time** (`InOutWRte_RvrtTms`, "auto revert" in the integration). Without it, forced charging continues if
  Home Assistant fails. The integration has no such revert time for the minimum reserve.
- Charging from the grid counts as grid import and can cause a peak itself, including the recharge with 500 W.

### Still open

- Does forced charging end by itself after a longer time when the battery is full?
- Does the Modbus value survive an inverter restart? Does the device tolerate frequent writing?
- Does writing again extend the revert time? Continuous operation would need this.
