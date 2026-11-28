/*
  MDP starter firmware: Wi-Fi (TCP), ESP32-S3 DevKitC-1
  Same commands as the Bluetooth starter, over MDP's Wi-Fi adapter.

  ---------------- CHANGE THESE ----------------
  DEVICE_ID      Your board's id. It must match device_id in your rulebook,
                 and be unique on your station, e.g. team1_fan.
                 Letters, digits and _ only.
  WIFI_SSID      The Wi-Fi network the MDP desk tells you (the stations'
  WIFI_PASSWORD  network, so your station can reach the board).
  LED_PIN        38 on board v1.1, 48 on v1.0 (printed on the board).
  ----------------------------------------------

  Build: as the Bluetooth starter (esp32 board support 3.3.x, "ESP32S3 Dev
  Module", UART port; libraries Adafruit NeoPixel and ESP32Servo).

  After upload, open the Serial Monitor at 115200 baud: the board prints
  its address, e.g. "MDP starter (Wi-Fi) ready as team1_fan at
  192.168.1.50:3333". Send that address to the MDP desk with your rulebook;
  connect with adapter wifi and that address.

  The board listens on TCP port 3333 and MDP connects to it. Every message,
  both ways, is one line ending in \n:
    get_device_id                 replies DEVICE_ID:<DEVICE_ID>
    set_indicator_color:r,g,b     sets the LED (each 0-255)
    set_indicator_off             LED off
    actuator_extend               servo on ACTUATOR_PIN to 180
    actuator_retract              servo to 0
    actuator_set_position:<0-180> servo to that angle
  After carrying out a command it replies "ACK: <the command>".

  Not included: leases (see the guide's protocol section).
  A board's address can change if it reconnects to Wi-Fi; if it does,
  send the new one to the desk.
*/

// ---------------- CHANGE THESE ----------------
static const char* DEVICE_ID = "team1_fan";
static const char* WIFI_SSID = "network name";
static const char* WIFI_PASSWORD = "network password";
#define LED_PIN 38
#define ACTUATOR_PIN 14
// ----------------------------------------------

#include <WiFi.h>
#include <Adafruit_NeoPixel.h>
#include <Arduino.h>
#include <ESP32Servo.h>

#define MDP_PORT 3333

WiFiServer server(MDP_PORT);
WiFiClient mdp;
String line;

Adafruit_NeoPixel pixels(1, LED_PIN, NEO_GRB + NEO_KHZ800);
Servo actuator;

void setIndicator(uint8_t r, uint8_t g, uint8_t b) {
  pixels.setPixelColor(0, pixels.Color(r, g, b));
  pixels.show();
}

void sendLine(const String &out) {
  if (mdp && mdp.connected()) {
    mdp.print(out);
    mdp.print("\n");
  }
}

void handle(String rx) {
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

void connectWifi() {
  WiFi.mode(WIFI_STA);
  WiFi.setHostname(DEVICE_ID);
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
  Serial.printf("Joining %s", WIFI_SSID);
  while (WiFi.status() != WL_CONNECTED) {
    setIndicator(20, 10, 0);  // amber while joining
    delay(250);
    setIndicator(0, 0, 0);
    delay(250);
    Serial.print(".");
  }
  Serial.printf("\nMDP starter (Wi-Fi) ready as %s at %s:%d\n", DEVICE_ID,
                WiFi.localIP().toString().c_str(), MDP_PORT);
}

void setup() {
  Serial.begin(115200);
  delay(500);

  pixels.begin();
  pixels.setBrightness(50);
  setIndicator(0, 0, 0);

  actuator.attach(ACTUATOR_PIN);
  actuator.write(90);

  connectWifi();
  server.begin();
}

void loop() {
  if (WiFi.status() != WL_CONNECTED) {
    connectWifi();
  }

  // One MDP connection at a time; a new one replaces the old.
  WiFiClient incoming = server.accept();
  if (incoming) {
    if (mdp) mdp.stop();
    mdp = incoming;
    line = "";
    Serial.printf("MDP connected from %s\n",
                  mdp.remoteIP().toString().c_str());
  }

  while (mdp && mdp.connected() && mdp.available()) {
    char c = mdp.read();
    if (c == '\n') {
      handle(line);
      line = "";
    } else if (c != '\r' && line.length() < 200) {
      line += c;
    }
  }
  delay(5);
}
