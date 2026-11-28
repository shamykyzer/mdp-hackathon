/*
  MDP starter firmware: Bluetooth LE, ESP32-S3 DevKitC-1
  Based on NearHuman's indicator + actuator node.

  ---------------- CHANGE THESE ----------------
  DEVICE_ID   Your board's id. It must match device_id in your rulebook,
              and be unique on your station, e.g. team1_light.
              Letters, digits and _ only.
  LED_PIN     38 on board v1.1, 48 on v1.0 (printed on the board).
  ----------------------------------------------

  Build: Arduino IDE 2 or arduino-cli, board support "esp32 by Espressif
  Systems" version 3.3.x (NOT 4.0: its Bluetooth library is different and
  this sketch will not compile), board "ESP32S3 Dev Module", USB-C port
  labelled UART. Libraries: Adafruit NeoPixel, ESP32Servo.

  What MDP sends, and what this board does (one line each, no newline over
  Bluetooth):
    get_device_id                 replies DEVICE_ID:<DEVICE_ID>
    set_indicator_color:r,g,b     sets the LED (each 0-255)
    set_indicator_off             LED off
    actuator_extend               servo on ACTUATOR_PIN to 180
    actuator_retract              servo to 0
    actuator_set_position:<0-180> servo to that angle
  After carrying out a command it replies "ACK: <the command>".

  Not included: leases. To show "Lost connection", add lease_start,
  lease_renew and lease_end handling (see the guide's protocol section).

  The Bluetooth name is DEVICE_ID; MDP's scan lists it with the board's
  address, which you send to the MDP desk with your rulebook.
*/

// ---------------- CHANGE THESE ----------------
static const char* DEVICE_ID = "team1_light";
#define LED_PIN 38
#define ACTUATOR_PIN 14
// ----------------------------------------------

#include <BLEDevice.h>
#include <BLEUtils.h>
#include <BLEServer.h>
#include <BLE2902.h>
#include <Adafruit_NeoPixel.h>
#include <Arduino.h>
#include <ESP32Servo.h>

// MDP's Bluetooth service (Nordic UART). Don't change these.
#define SERVICE_UUID           "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
#define CHARACTERISTIC_UUID_RX "6e400002-b5a3-f393-e0a9-e50e24dcca9e"  // MDP -> board
#define CHARACTERISTIC_UUID_TX "6e400003-b5a3-f393-e0a9-e50e24dcca9e"  // board -> MDP

BLECharacteristic *pTxCharacteristic = nullptr;
bool deviceConnected = false;

Adafruit_NeoPixel pixels(1, LED_PIN, NEO_GRB + NEO_KHZ800);
Servo actuator;

void sendLine(const String &line) {
  if (!deviceConnected || !pTxCharacteristic) return;
  pTxCharacteristic->setValue(line.c_str());
  pTxCharacteristic->notify();
}

void setIndicator(uint8_t r, uint8_t g, uint8_t b) {
  pixels.setPixelColor(0, pixels.Color(r, g, b));
  pixels.show();
}

class ServerCallbacks : public BLEServerCallbacks {
  void onConnect(BLEServer *server) override { deviceConnected = true; }
  void onDisconnect(BLEServer *server) override {
    deviceConnected = false;
    server->startAdvertising();
  }
};

class RxCallbacks : public BLECharacteristicCallbacks {
  void onWrite(BLECharacteristic *c) override {
    String rx = c->getValue();
    rx.trim();
    if (!rx.length()) return;

    if (rx == "get_device_id") {
      sendLine(String("DEVICE_ID:") + DEVICE_ID);
      return;
    }
    if (rx.startsWith("set_indicator_color")) {
      int r = 0, g = 0, b = 0;
      sscanf(rx.c_str(), "set_indicator_color:%d,%d,%d", &r, &g, &b);
      setIndicator(constrain(r, 0, 255), constrain(g, 0, 255),
                   constrain(b, 0, 255));
    } else if (rx == "set_indicator_off") {
      setIndicator(0, 0, 0);
    } else if (rx == "actuator_extend") {
      actuator.write(180);
    } else if (rx == "actuator_retract") {
      actuator.write(0);
    } else if (rx.startsWith("actuator_set_position")) {
      int value = rx.substring(rx.indexOf(":") + 1).toInt();
      actuator.write(constrain(value, 0, 180));
    } else {
      return;  // unknown command: no ACK, so MDP records it unacknowledged
    }
    sendLine("ACK: " + rx);
  }
};

void setup() {
  Serial.begin(115200);
  delay(500);

  pixels.begin();
  pixels.setBrightness(50);
  setIndicator(0, 0, 0);

  actuator.attach(ACTUATOR_PIN);
  actuator.write(90);

  BLEDevice::init(DEVICE_ID);
  BLEServer *server = BLEDevice::createServer();
  server->setCallbacks(new ServerCallbacks());
  BLEService *service = server->createService(SERVICE_UUID);

  pTxCharacteristic = service->createCharacteristic(
      CHARACTERISTIC_UUID_TX, BLECharacteristic::PROPERTY_NOTIFY);
  pTxCharacteristic->addDescriptor(new BLE2902());

  BLECharacteristic *rx = service->createCharacteristic(
      CHARACTERISTIC_UUID_RX,
      BLECharacteristic::PROPERTY_WRITE | BLECharacteristic::PROPERTY_WRITE_NR);
  rx->setCallbacks(new RxCallbacks());

  service->start();
  BLEDevice::startAdvertising();

  Serial.printf("MDP starter (Bluetooth) ready as %s\n", DEVICE_ID);
}

void loop() {
  delay(1000);
}
