# Wiring

For the rebuilt machine (Klipper on the MKS Gen v1.4). The old plotter needs no rewiring to write today.

Not yet wired or powered by anyone: check each line against the board's silkscreen before switching on.

## Board connections

| Board connector | Pin | Goes to | Notes |
|---|---|---|---|
| X motor | | X motor (pen, on the beam) | TMC2209 in the socket, jumpers for 1/16 |
| Y motor | | Y motor (bed) | TMC2209, 1/16 |
| Z motor (both sockets) | | the two Z motors | DRV8825 as before |
| X- endstop | D3 | X optical sensor, at the right-hand end | as on the old plotter |
| Y- endstop | D14 | Y switch, where the bed is fully **back** | moved from the front |
| Z- endstop | D18 | Z optical sensor, at the **top** of the travel | moved from the bottom |
| X+ endstop | D2 | paper sensor on the pen head's slotted arm | new |
| Servo 1 | D11 | pen lift servo | |
| Servo 2 | D6 | cup and roller arm servo | |
| Servo 3 | D5 | left page clamp servo | |
| Servo 4 | D4 | right page clamp servo | |
| Heated bed output | D8 | vacuum pump, 12 V | diode across the pump |
| Fan output | D9 | vent valve, 12 V | diode across the coil |
| Hotend output | D10 | LED ring | 12 V ring, or a resistor for a 5 V one |
| EXP1, EXP2 | | LCD | as before |
| USB | | Raspberry Pi | |

## Three things that damage boards

1. **Servo power.** Four servos draw more than the board's 5 V regulator gives; stalled, an SG90 takes about 0.7 A. Feed the servos' red wires from a separate 5 V 3 A regulator (a "UBEC") on the 12 V supply, not from the board: only each servo's signal wire and ground go to the servo header. Join the regulator's ground to the board's.
2. **Pump and valve.** Both are coils. Fit a diode (1N4007 or similar) across each, stripe towards +12 V, or the switching transistor takes the spike every time they turn off.
3. **Driver direction and current.** A TMC2209 put in backwards dies at power-on. Match its pins to the socket's labels, and set its current (about 0.8 A for these motors) with the motors unplugged.

## Raspberry Pi

- Powered from its own 5 V 3 A supply, not from the board.
- Camera Module 3 on the camera ribbon; a 300 mm ribbon reaches the arm.
- USB to the MKS board. Klipper, Moonraker and a camera streamer (crowsnest) from MainsailOS or KIAUH.
- On the same network as the Mac. The connector reaches it at `http://<pi's name or address>`.

## Power-on order, the first time

1. Board alone on USB: flash Klipper, check it connects.
2. 12 V on, motors unplugged: check driver voltages, endstops (`QUERY_ENDSTOPS`) and the paper sensor (`QUERY_PROBE`).
3. Motors in, one axis at a time, with `FORCE_MOVE` at low speed, a hand on the power switch.
4. Servos one at a time (`SET_SERVO SERVO=pen ANGLE=60`), nothing attached to their horns.
5. Pump and valve (`VACUUM_ON`, `VACUUM_OFF`).
