<p align="center"><a href="https://github.com/aris-radio"><img src="https://raw.githubusercontent.com/aris-radio/.github/main/brand/banner.svg" alt="ARIS Radio. One open language for every device." width="100%"></a></p>

# lib-arisr-c

Host side of an ARISR radio module: what a PC, a Raspberry Pi or another microcontroller uses to talk to it, over USB
serial or SPI.

## Command line

```bash
pip install ./python
export ARISR_PORT=/dev/ttyUSB0
arisr doctor                                # what is wrong, and what to do
arisr info
arisr config --net-a ARIS --region EU868 --sf 9     # asks for the key; "arisr keygen" makes one
arisr send "door open" --to 02:11:22:33:44:55       # waits for the acknowledgement
arisr listen
arisr peers
arisr monitor                                       # every chunk on the air
arisr range --to 02:11:22:33:44:55 --csv walk.csv   # quality of the link: losses, repetitions, signal
```

### Measurements that any device understands

```bash
arisr measure temperature=21.5 battery=80           # to everyone
arisr measure --set switch=1 --to 02:11:22:33:44:55 # an order, for one node
```

Any ARIS device reads them, whoever made it: it is [ARIS Data](https://aris-radio.github.io/documentation/build/data.html).

### Home Assistant and MQTT

```bash
pip install './python[mqtt]'
arisr bridge --broker homeassistant.local --user aris
```

The sensors that arrive by radio appear in Home Assistant by themselves, and its switches work by radio. Only authenticated messages go through.

### Without LoRa

`arisr config --radio fsk50` changes the module to FSK at 50 kbit/s: 9 times faster than SF7, and a shorter range. The whole network must use the same.

### Changing the key by radio

Give each module its own administration key with `arisr config --admin`, and write them down in a file, one line for each module: its MAC and that key.
Then, from any module of the network:

```bash
arisr rekey modules.txt     # asks for the next key; it only changes when all of them have it
```

To leave a lost module out, remove its line first. Keep that file as safe as the network key.

## Python

```python
from arisr import Module
with Module("/dev/ttyUSB0") as m:
    h = m.send(b"\x01\x02", to="02:11:22:33:44:55", reliable=True)
    print("delivered" if m.wait(h) else "lost")
    for msg in m.messages(timeout=60):
        if msg.authenticated:
            print(msg.origin, msg.data)
```

`arisr.data` packs and reads measurements: `m.send(data.pack(temperature=21.5), type=data.MEASURES)`.

## C

`include/arisr.h` and `source/arisr.c`: C99, no dynamic memory, no threads, 2.2 KB of RAM. `source/arisr_serial.c` adds
serial ports of Linux, macOS, BSD and Windows. For anything else give it two functions, read and write:
[`examples/arduino_spi`](examples/arduino_spi) does it with the SPI bus. See [`examples/listen.c`](examples/listen.c).

```bash
make            # bin/libarisr.a and bin/listen
make test       # no hardware needed
```

## Tested

Linux and macOS builds; both drivers end to end against the real firmware in emulated boards (`make test-emulated` with
`firmware-core/emulation` running). Not tested yet: a physical module, the Windows serial port, the Arduino example.

GPL-2.0-or-later.
