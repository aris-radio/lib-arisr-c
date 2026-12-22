/* ARISR module on the SPI bus of an Arduino, ESP32 or ESP8266.
 *
 *   module   HOST_SCK  HOST_MISO  HOST_MOSI  HOST_NSS   HOST_IRQ   GND
 *   Uno      13        12         11         10         2          GND   (3.3 V module: level shifter needed on a 5 V board)
 *   ESP32    18        19         23         5          4          GND
 *
 * Copy arisr.h and arisr.c next to this sketch. On an ATmega328 build with -DARISR_HOST_MAX=256. */
#include <SPI.h>
extern "C" {
#include "arisr.h"
}
#if defined(ESP32)
const int NSS_PIN = 5, IRQ_PIN = 4;
#else
const int NSS_PIN = 10, IRQ_PIN = 2;
#endif

static const SPISettings BUS(1000000, MSBFIRST, SPI_MODE0);     // the module accepts up to 1 MHz
static uint8_t early[64];                                       // bytes the module sent while we were writing
static uint8_t early_n;

static int spi_read(void *, uint8_t *b, size_t n) {
  if (early_n) { *b = early[0]; memmove(early, early + 1, --early_n); return 1; }
  if (!n || !digitalRead(IRQ_PIN)) return 0;
  SPI.beginTransaction(BUS); digitalWrite(NSS_PIN, LOW);
  *b = SPI.transfer(0);
  digitalWrite(NSS_PIN, HIGH); SPI.endTransaction();
  return 1;
}
static int spi_write(void *, const uint8_t *b, size_t n) {
  SPI.beginTransaction(BUS); digitalWrite(NSS_PIN, LOW);
  while (n--) {                                                 // zeros are filler between frames, a frame may contain them
    bool data = digitalRead(IRQ_PIN);
    uint8_t in = SPI.transfer(*b++);
    if ((data || in) && early_n < sizeof early) early[early_n++] = in;
  }
  digitalWrite(NSS_PIN, HIGH); SPI.endTransaction();
  return 0;
}
static uint32_t now(void *) { return millis(); }
static const arisr_io_t io = { spi_read, spi_write, now, NULL };
static arisr_t radio;

static void message(void *, const arisr_message_t *m) { Serial.write(m->data, m->len); Serial.println(); }

void setup() {
  Serial.begin(115200);
  pinMode(NSS_PIN, OUTPUT); digitalWrite(NSS_PIN, HIGH);
  pinMode(IRQ_PIN, INPUT);
  SPI.begin();
  arisr_open(&radio, &io, NULL);
  arisr_on_message(&radio, message, NULL);
  arisr_info_t i;
  Serial.println(arisr_get_info(&radio, &i) == 0 ? "module found" : "no answer: check the wiring");
}

void loop() {
  static uint32_t last;
  arisr_poll(&radio, 20);
  if (millis() - last > 60000) { last = millis(); arisr_send(&radio, 0, NULL, "hello from Arduino", 18, 0); }
}
