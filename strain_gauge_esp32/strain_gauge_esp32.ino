#include <Arduino.h>

constexpr int ADC_PIN = 34;
constexpr int ADC_MAX = 4095;
constexpr float VOLTAGE_MAX = 3.3f;

void setup() {
  Serial.begin(115200);
  analogReadResolution(12);
}

void loop() {
  const int adc = analogRead(ADC_PIN);
  const float voltage = adc * VOLTAGE_MAX / ADC_MAX;

  Serial.printf("%d | %.3f V\n", adc, voltage);
  delay(100);
}
