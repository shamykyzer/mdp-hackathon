/*
  MDP starter firmware: Arduino UNO over USB serial
  Matches the ESP32 starters (mdp_starter_ble, mdp_starter_wifi).

  ---------------- CHANGE THESE ----------------
  DEVICE_ID   Your board's id. It must match device_id in your rulebook,
              and be unique on your station, e.g. team1_uno.
              Letters, digits and _ only.
  Pins below match the starter kit wiring suggested here; change them to
  match how you wired your board.
  ----------------------------------------------

  Wiring (starter kit):
    LED        pin 7 -> 220 ohm resistor -> LED -> GND (the on-board LED on
               pin 13 copies it, so you can test with nothing wired)
    Buzzer     pin 6 -> buzzer + ; buzzer - -> GND
    Servo      signal pin 9, red 5V, brown/black GND
    Button     pin 2 -> button -> GND (uses the internal pull-up)
    Distance   HC-SR04: VCC 5V, GND, TRIG pin 11, ECHO pin 12

  Link: USB serial at 38400 baud. Every message, both ways, is one line
  ending in \n. What MDP sends, and what this board does:
    get_device_id      replies DEVICE_ID:<DEVICE_ID>
    led_on             LED on
    led_off            LED off (the safe state)
    buzzer_beep:<ms>   beeps for that many milliseconds (capped at 5000 here;
                       your rulebook should cap it lower)
    servo_set:<0-180>  moves the servo to that angle
    distance_cm        replies telemetry:distance_cm:<value> (a reading MDP
                       asks for with pull_telemetry)
  After carrying out a command it replies "ACK: <the command>", exactly as
  received. An unknown command gets no reply, so MDP records it as
  unacknowledged.

  The board also sends, without being asked:
    DEVICE_ID:<id>                    once at start-up (the UNO restarts
                                      whenever the station opens its port)
    telemetry:distance_cm:<value>     every second (0 means no echo)
    {"type":"event","event":"button","value":1,"seq":N}   on press,
                                      value 0 on release
  seq rises with every event and keeps rising across restarts (a restart
  counter in EEPROM), because MDP drops an event whose seq is not higher
  than the last one it accepted from this board.

  Not included: leases. To show "Lost connection", add lease_start,
  lease_renew and lease_end handling (see the guide's protocol section).

  Build: Arduino IDE 2, board "Arduino Uno". Libraries: Servo and EEPROM,
  both built in. Flash it from your laptop, then the MDP desk plugs the UNO
  into your station.
*/

// ---------------- CHANGE THESE ----------------
static const char DEVICE_ID[] = "team1_uno";
const int LED_PIN = 7;
const int BUZZER_PIN = 6;
const int SERVO_PIN = 9;
const int BUTTON_PIN = 2;
const int TRIG_PIN = 11;
const int ECHO_PIN = 12;
// ----------------------------------------------

#include <Servo.h>
#include <EEPROM.h>

const unsigned long BAUD = 38400;
const unsigned long TELEMETRY_EVERY_MS = 1000;
const unsigned long MAX_BEEP_MS = 5000;

Servo servo;
char line[64];
byte lineLen = 0;
unsigned long seq = 0;
unsigned long lastTelemetry = 0;
int lastButton = HIGH;
unsigned long lastButtonChange = 0;

void setLed(bool on) {
  digitalWrite(LED_PIN, on ? HIGH : LOW);
  digitalWrite(LED_BUILTIN, on ? HIGH : LOW);
}

long readDistanceCm() {
  digitalWrite(TRIG_PIN, LOW);
  delayMicroseconds(2);
  digitalWrite(TRIG_PIN, HIGH);
  delayMicroseconds(10);
  digitalWrite(TRIG_PIN, LOW);
  unsigned long echo = pulseIn(ECHO_PIN, HIGH, 30000UL);  // ~5 m max
  return echo ? (long)(echo / 58UL) : 0;
}

void sendDistance() {
  Serial.print(F("telemetry:distance_cm:"));
  Serial.println(readDistanceCm());
}

void ack(const char *command) {
  Serial.print(F("ACK: "));
  Serial.println(command);
}

// Parses the number after "name:"; returns false if there is none.
bool argument(const char *command, const char *name, long &value) {
  size_t n = strlen(name);
  if (strncmp(command, name, n) != 0 || command[n] != ':') return false;
  char *end;
  value = strtol(command + n + 1, &end, 10);
  return end != command + n + 1 && *end == '\0';
}

void handle(const char *command) {
  long value;
  if (strcmp(command, "get_device_id") == 0) {
    Serial.print(F("DEVICE_ID:"));
    Serial.println(DEVICE_ID);
    return;
  }
  if (strcmp(command, "led_on") == 0) {
    setLed(true);
  } else if (strcmp(command, "led_off") == 0) {
    setLed(false);
  } else if (argument(command, "buzzer_beep", value) && value >= 0) {
    tone(BUZZER_PIN, 1000, (unsigned long)min(value, (long)MAX_BEEP_MS));
  } else if (argument(command, "servo_set", value) && value >= 0 &&
             value <= 180) {
    servo.write((int)value);
  } else if (strcmp(command, "distance_cm") == 0) {
    sendDistance();
  } else {
    return;  // unknown command: no ACK
  }
  ack(command);
}

void sendButtonEvent(int value) {
  seq++;
  Serial.print(F("{\"type\":\"event\",\"event\":\"button\",\"value\":"));
  Serial.print(value);
  Serial.print(F(",\"seq\":"));
  Serial.print(seq);
  Serial.println(F("}"));
}

void setup() {
  pinMode(LED_PIN, OUTPUT);
  pinMode(LED_BUILTIN, OUTPUT);
  pinMode(BUZZER_PIN, OUTPUT);
  pinMode(BUTTON_PIN, INPUT_PULLUP);
  pinMode(TRIG_PIN, OUTPUT);
  pinMode(ECHO_PIN, INPUT);
  setLed(false);
  servo.attach(SERVO_PIN);
  servo.write(90);

  // A restart counter, so seq keeps rising across restarts.
  unsigned long boots = 0;
  EEPROM.get(0, boots);
  if (boots == 0xFFFFFFFFUL) boots = 0;  // a new board's EEPROM
  boots++;
  EEPROM.put(0, boots);
  seq = boots * 100000UL;

  Serial.begin(BAUD);
  delay(100);
  Serial.print(F("DEVICE_ID:"));
  Serial.println(DEVICE_ID);
}

void loop() {
  while (Serial.available()) {
    char c = Serial.read();
    if (c == '\n') {
      line[lineLen] = '\0';
      if (lineLen) handle(line);
      lineLen = 0;
    } else if (c != '\r' && lineLen < sizeof(line) - 1) {
      line[lineLen++] = c;
    }
  }

  int button = digitalRead(BUTTON_PIN);
  if (button != lastButton && millis() - lastButtonChange > 30) {
    lastButtonChange = millis();
    lastButton = button;
    sendButtonEvent(button == LOW ? 1 : 0);  // pressed pulls the pin LOW
  }

  if (millis() - lastTelemetry >= TELEMETRY_EVERY_MS) {
    lastTelemetry = millis();
    sendDistance();
  }
}
