/*
  Team 2 UNO display firmware: Arduino UNO over USB serial
  Team-built firmware (guide section 3, "Build your own board"), based on
  the MDP UNO starter (firmware/templates/mdp_starter_uno). It keeps every
  starter command and adds an RGB LED colour and a 7-segment digit.

  The board never picks a colour or a digit by itself. It only reports
  distance; the MDP station's rules decide what to show and send the
  commands below, so every change is checked and logged by the station.

  Wiring (team 2):
    RGB LED    red pin 2, green pin 3, blue pin 4 (on = HIGH)
    Buzzer     pin 5 -> buzzer + ; buzzer - -> GND
    Distance   HC-SR04: VCC 5V, GND, TRIG pin 6, ECHO pin 7
    7-segment  segments A,B,C,D,E,F,G,DP on pins 8,9,10,11,12,13,A0,A1
               (segment on = HIGH)
    Button     pin A2 -> button -> GND (uses the internal pull-up)
    Servo      signal pin A3, red 5V, brown/black GND
  Pin 13 is segment F here, so unlike the starter this sketch does not
  copy the LED to the on-board LED (that would light segment F).

  Link: USB serial at 38400 baud. Every message, both ways, is one line
  ending in \n. What MDP sends, and what this board does:
    get_device_id      replies DEVICE_ID:<DEVICE_ID>
    led_on             red LED on (green and blue untouched)
    led_off            the safe state: RGB LED off, display off, buzzer off
    buzzer_beep:<ms>   beeps for that many milliseconds (capped at 5000 here;
                       the rulebook caps it lower)
    servo_set:<0-180>  moves the servo to that angle
    distance_cm        replies telemetry:distance_cm:<value>
    set_color:r,g,b    each of r, g, b is 0 or 1: drives red, green, blue
    show_digit:<0-9>   shows that digit on the 7-segment display
    display_off        all segments off
  After carrying out a command it replies "ACK: <the command>", exactly as
  received. An unknown or malformed command, or one with an out-of-range
  argument, gets no reply and changes nothing, so MDP records it as
  unacknowledged.

  The board also sends, without being asked:
    DEVICE_ID:<id>                    once at start-up
    telemetry:distance_cm:<value>     every second (0 means no echo)
    {"type":"event","event":"button","value":1,"seq":N}   on press,
                                      value 0 on release
  seq keeps rising across restarts (a restart counter in EEPROM).

  Not included: leases.

  Build: board "Arduino Uno". Libraries: Servo and EEPROM, both built in.
  scripts/flash.sh uno_display <port> sets DEVICE_ID from TEAM in config.env.
*/

// ---------------- CHANGE THESE ----------------
static const char DEVICE_ID[] = "team2_uno";
const int LED_PIN = 2;      // RGB red; led_on drives this one
const int GREEN_PIN = 3;
const int BLUE_PIN = 4;
const int BUZZER_PIN = 5;
const int SERVO_PIN = A3;
const int BUTTON_PIN = A2;
const int TRIG_PIN = 6;
const int ECHO_PIN = 7;
// 7-segment display, segments A, B, C, D, E, F, G, DP
const int SEGMENT_PINS[8] = {8, 9, 10, 11, 12, 13, A0, A1};
// ----------------------------------------------

#include <Servo.h>
#include <EEPROM.h>

const unsigned long BAUD = 38400;
const unsigned long TELEMETRY_EVERY_MS = 1000;
const unsigned long MAX_BEEP_MS = 5000;

// Bit i is segment i (A = bit 0 ... DP = bit 7).
const byte DIGITS[10] = {
  0b00111111,  // 0: A B C D E F
  0b00000110,  // 1: B C
  0b01011011,  // 2: A B D E G
  0b01001111,  // 3: A B C D G
  0b01100110,  // 4: B C F G
  0b01101101,  // 5: A C D F G
  0b01111101,  // 6: A C D E F G
  0b00000111,  // 7: A B C
  0b01111111,  // 8: A B C D E F G
  0b01101111,  // 9: A B C D F G
};

Servo servo;
char line[64];
byte lineLen = 0;
unsigned long seq = 0;
unsigned long lastTelemetry = 0;
int lastButton = HIGH;
unsigned long lastButtonChange = 0;

void setColor(bool r, bool g, bool b) {
  digitalWrite(LED_PIN, r ? HIGH : LOW);
  digitalWrite(GREEN_PIN, g ? HIGH : LOW);
  digitalWrite(BLUE_PIN, b ? HIGH : LOW);
}

void setSegments(byte bits) {
  for (byte i = 0; i < 8; i++) {
    digitalWrite(SEGMENT_PINS[i], (bits >> i) & 1 ? HIGH : LOW);
  }
}

void safeState() {
  setColor(false, false, false);
  setSegments(0);
  noTone(BUZZER_PIN);
  digitalWrite(BUZZER_PIN, LOW);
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

bool isBit(char c) { return c == '0' || c == '1'; }

// set_color:r,g,b with each exactly "0" or "1"; anything else is rejected.
bool colorArgs(const char *command, bool &r, bool &g, bool &b) {
  static const char prefix[] = "set_color:";
  const size_t n = sizeof(prefix) - 1;
  if (strncmp(command, prefix, n) != 0) return false;
  const char *a = command + n;
  if (strlen(a) != 5 || !isBit(a[0]) || a[1] != ',' || !isBit(a[2]) ||
      a[3] != ',' || !isBit(a[4])) {
    return false;
  }
  r = a[0] == '1';
  g = a[2] == '1';
  b = a[4] == '1';
  return true;
}

// show_digit:<d> with d a single digit 0-9; anything else is rejected.
bool digitArg(const char *command, byte &digit) {
  static const char prefix[] = "show_digit:";
  const size_t n = sizeof(prefix) - 1;
  if (strncmp(command, prefix, n) != 0) return false;
  const char *a = command + n;
  if (strlen(a) != 1 || a[0] < '0' || a[0] > '9') return false;
  digit = (byte)(a[0] - '0');
  return true;
}

void handle(const char *command) {
  long value;
  bool r, g, b;
  byte digit;
  if (strcmp(command, "get_device_id") == 0) {
    Serial.print(F("DEVICE_ID:"));
    Serial.println(DEVICE_ID);
    return;
  }
  if (strcmp(command, "led_on") == 0) {
    digitalWrite(LED_PIN, HIGH);
  } else if (strcmp(command, "led_off") == 0) {
    safeState();
  } else if (argument(command, "buzzer_beep", value) && value >= 0) {
    tone(BUZZER_PIN, 1000, (unsigned long)min(value, (long)MAX_BEEP_MS));
  } else if (argument(command, "servo_set", value) && value >= 0 &&
             value <= 180) {
    servo.write((int)value);
  } else if (strcmp(command, "distance_cm") == 0) {
    sendDistance();
  } else if (colorArgs(command, r, g, b)) {
    setColor(r, g, b);
  } else if (digitArg(command, digit)) {
    setSegments(DIGITS[digit]);
  } else if (strcmp(command, "display_off") == 0) {
    setSegments(0);
  } else {
    return;  // unknown or malformed command: no ACK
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
  pinMode(GREEN_PIN, OUTPUT);
  pinMode(BLUE_PIN, OUTPUT);
  for (byte i = 0; i < 8; i++) pinMode(SEGMENT_PINS[i], OUTPUT);
  pinMode(BUZZER_PIN, OUTPUT);
  pinMode(BUTTON_PIN, INPUT_PULLUP);
  pinMode(TRIG_PIN, OUTPUT);
  pinMode(ECHO_PIN, INPUT);
  safeState();  // start dark; only station commands change what is shown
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
