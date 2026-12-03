#include <Arduino.h>
#include <Wire.h>
#include <VL53L0X.h>
#include <VL53L1X.h>

constexpr int ADC_PIN = 34;
constexpr int ADC_MAX = 4095;
constexpr float VOLTAGE_MAX = 3.3f;
constexpr int SDA_PIN = 21;
constexpr int SCL_PIN = 22;
constexpr uint8_t TOF_ADDRESS = 0x29;
constexpr uint16_t RANGE_PERIOD_MS = 50;

VL53L0X sensorL0;
VL53L1X sensorL1;
QueueHandle_t distances;

// I2C has its own task. The ADC loop never waits for a distance measurement.
void readDistance(void *) {
  if (!Wire.begin(SDA_PIN, SCL_PIN)) {
    vTaskDelete(nullptr);
    return;
  }
  delay(10);
  Wire.setTimeOut(20);
  Wire.beginTransmission(TOF_ADDRESS);
  bool present = Wire.endTransmission() == 0;
  bool isL0 = present && sensorL0.readReg(VL53L0X::IDENTIFICATION_MODEL_ID) == 0xEE;
  sensorL0.setTimeout(100);
  sensorL1.setTimeout(100);
  bool ready = false;
  if (isL0 && sensorL0.init()) {
    sensorL0.startContinuous(RANGE_PERIOD_MS);
    ready = true;
  } else if (present && !isL0 && sensorL1.init()) {
    ready = sensorL1.setMeasurementTimingBudget(33000);
    if (ready) sensorL1.startContinuous(RANGE_PERIOD_MS);
  }
  if (!ready) {
    vTaskDelete(nullptr);
    return;
  }

  for (;;) {
    uint16_t mm = 0;
    bool newReading = false;
    if (isL0 && (sensorL0.readReg(VL53L0X::RESULT_INTERRUPT_STATUS) & 7)) {
      // Bits 6:3 carry the device status. 11 means ranging completed.
      uint8_t status = (sensorL0.readReg(VL53L0X::RESULT_RANGE_STATUS) >> 3) & 15;
      mm = sensorL0.readRangeContinuousMillimeters();
      if (sensorL0.timeoutOccurred() || status != 11 || mm >= 8190) mm = 0;
      newReading = true;
    } else if (!isL0 && sensorL1.dataReady()) {
      mm = sensorL1.read(false);
      if (sensorL1.ranging_data.range_status != VL53L1X::RangeValid || mm == UINT16_MAX) mm = 0;
      newReading = true;
    }
    if (newReading) xQueueOverwrite(distances, &mm);
    delay(5);
  }
}

void setup() {
  Serial.begin(115200);
  analogReadResolution(12);
  distances = xQueueCreate(1, sizeof(uint16_t));
  if (distances) xTaskCreate(readDistance, "distance", 4096, nullptr, 1, nullptr);
}

void loop() {
  static TickType_t nextSample = xTaskGetTickCount();
  const int adc = analogRead(ADC_PIN);
  const float voltage = adc * VOLTAGE_MAX / ADC_MAX;
  uint16_t mm;
  if (distances && xQueueReceive(distances, &mm, 0) == pdTRUE) {
    // One suffix per new optical result. Zero explicitly invalidates the last result.
    Serial.printf("%d | %.3f V | %u mm\n", adc, voltage, static_cast<unsigned>(mm));
  } else {
    Serial.printf("%d | %.3f V\n", adc, voltage);
  }
  vTaskDelayUntil(&nextSample, pdMS_TO_TICKS(10));
}
