// Unbrick known-good test firmware: prints a hello line every second and blinks the board LED if it has one.
#include <Arduino.h>
#ifndef LED_BUILTIN
#define LED_BUILTIN 2
#endif
void setup() { Serial.begin(115200); pinMode(LED_BUILTIN, OUTPUT); }
void loop() {
  static bool on = false; on = !on;
  digitalWrite(LED_BUILTIN, on ? HIGH : LOW);
  Serial.println("Unbrick hello: this board works");
  delay(1000);
}
