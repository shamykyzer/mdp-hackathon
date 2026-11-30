/*
  Team 2 UNO display firmware: Arduino UNO over USB serial
  Team-built firmware (guide section 3, "Build your own board"), based on
  the MDP UNO starter (firmware/templates/mdp_starter_uno). It keeps every
  starter command and adds an RGB LED colour, a 7-segment digit and a
  parking-sensor style beep level (alert).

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
    led_off            the safe state: RGB LED off, display off, buzzer off,
                       alert level 0
    buzzer_beep:<ms>   beeps for that many milliseconds (capped at 5000 here;
                       the rulebook caps it lower)
    servo_set:<0-180>  moves the servo to that angle
    distance_cm        replies telemetry:distance_cm:<value>
    set_color:r,g,b    each of r, g, b is 0 or 1: drives red, green, blue
    show_digit:<0-9>   shows that digit on the 7-segment display
    display_off        all segments off
    alert:<0-4>        sets the parking-sensor beep level (beats at 2000 Hz):
                         0 silent
                         1 a 60 ms beep every 1000 ms
                         2 a 60 ms beep every 500 ms
                         3 a 60 ms beep every 200 ms
                         4 loops the "Never Gonna Give You Up" chorus riff
                           ("never gonna give you up, never gonna let you
                           down"), played note by note with millis(), no
                           delay(); setting level 4 again starts it from
                           the first note
                       The board keeps beeping in that rhythm until the
                       next alert or led_off. The station's rules pick the
                       level from distance; the board never does.
                       Safety cap: if level 4 (the melody) has run for more
                       than 10 s with no new alert command, the board drops
                       itself to level 3 (no message is sent). Any alert command,
                       including alert:4 again, restarts the 10 s.
                       buzzer_beep plays over a pattern: beats 1 to 3 wait
                       until it ends, and level 4's melody resumes after it.
    play_melody:<tempo_ms>,<n1>,...,<n16>
                       plays 16 steps once, each 100 to 500 ms long. Notes
                       are MIDI 48 to 96 (C3 to C7), or 0 for a rest.
                       Sets alert level 0. A new melody, alert or led_off
                       stops playback. A buzzer_beep takes precedence while
                       the melody clock keeps running.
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
const unsigned int ALERT_HZ = 2000;
const unsigned long ALERT_BEEP_MS = 60;
// Beat period per alert level; 0 means no beats (silent, or the melody at 4).
const unsigned long ALERT_PERIOD_MS[5] = {0, 1000, 500, 200, 0};
const byte ALERT_MAX = 4;
const unsigned long ALERT_LEVEL4_CAP_MS = 10000;  // level 4 drops to 3 after this

// Level 4 melody: the "Never Gonna Give You Up" chorus riff, 114 bpm.
// Hz per note (0 is a rest) and how long each step lasts in ms. Kept in
// PROGMEM (flash) so it costs no RAM. Each note sounds for its step minus
// MELODY_GAP_MS, so repeated notes stay separate.
const uint16_t MELODY_HZ[] PROGMEM = {
  440, 494, 587, 494,              // ne-ver gon-na
  740, 740, 659,                   // give you up
  440, 494, 587, 494,              // ne-ver gon-na
  659, 659, 587, 554, 494,         // let you down
  0,                               // rest before the loop
};
const uint16_t MELODY_MS[] PROGMEM = {
  132, 132, 132, 132,
  395, 395, 789,
  132, 132, 132, 132,
  395, 395, 395, 132, 395,
  263,
};
const byte MELODY_LEN = sizeof(MELODY_HZ) / sizeof(MELODY_HZ[0]);
const unsigned long MELODY_GAP_MS = 25;

const byte TUNE_STEPS = 16;
const char TUNE_PREFIX[] = "play_melody:";
const uint16_t MIDI_HZ[] PROGMEM = {
  131, 139, 147, 156, 165, 175, 185, 196, 208, 220, 233, 247,
  262, 277, 294, 311, 330, 349, 370, 392, 415, 440, 466, 494,
  523, 554, 587, 622, 659, 698, 740, 784, 831, 880, 932, 988,
  1047, 1109, 1175, 1245, 1319, 1397, 1480, 1568, 1661, 1760, 1865, 1976,
  2093,
};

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
char line[80];
byte lineLen = 0;
bool lineInvalid = false;
bool lineHasCR = false;
unsigned long seq = 0;
unsigned long lastTelemetry = 0;
int lastButton = HIGH;
byte alertLevel = 0;
unsigned long alertSince = 0;      // when the current level was set
unsigned long lastAlertBeat = 0;   // when the last 60 ms beat started
bool alertToneOn = false;          // level 4's melody is playing (not paused)
byte melodyIndex = 0;              // level 4: the note now playing
unsigned long melodyNoteStart = 0; // when that note started
unsigned long melodyNoteMs = 0;    // how long that note's step lasts
unsigned long manualBeepStart = 0; // last buzzer_beep, so a pattern waits for it
unsigned long manualBeepMs = 0;
unsigned long lastButtonChange = 0;
byte tuneNotes[TUNE_STEPS];
uint16_t tuneStepMs = 0;  // 0 when idle
unsigned long tuneStart = 0;
byte tuneStep = TUNE_STEPS;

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

bool manualBeepActive() {
  return millis() - manualBeepStart < manualBeepMs;
}

// Starts melody note melodyIndex now. Never blocks: tone() with a
// duration stops itself on a hardware timer.
void playMelodyNote() {
  uint16_t hz = pgm_read_word(&MELODY_HZ[melodyIndex]);
  melodyNoteMs = pgm_read_word(&MELODY_MS[melodyIndex]);
  melodyNoteStart = millis();
  if (hz > 0) {
    tone(BUZZER_PIN, hz, melodyNoteMs - MELODY_GAP_MS);
  } else {
    noTone(BUZZER_PIN);
  }
  alertToneOn = true;
}

// Sets the alert level and starts its pattern at once. Never blocks:
// tone() runs on a hardware timer, and updateAlert() does the rhythm.
void setAlert(byte level) {
  noTone(BUZZER_PIN);
  tuneStepMs = 0;
  alertToneOn = false;
  manualBeepMs = 0;
  melodyIndex = 0;  // any level change restarts the melody at note 0
  alertLevel = level;
  alertSince = millis();
  if (level == ALERT_MAX) {
    playMelodyNote();  // first note now; updateAlert() steps the rest
  } else if (level > 0) {
    tone(BUZZER_PIN, ALERT_HZ, ALERT_BEEP_MS);  // first beat now
    lastAlertBeat = millis();
  } else {
    digitalWrite(BUZZER_PIN, LOW);
  }
}

void updateTune() {
  if (tuneStepMs == 0) return;
  unsigned long elapsed = millis() - tuneStart;
  if (elapsed >= (unsigned long)tuneStepMs * TUNE_STEPS) {
    tuneStepMs = 0;
    return;
  }
  if (manualBeepActive()) return;
  byte step = elapsed / tuneStepMs;
  if (step == tuneStep) return;
  tuneStep = step;
  byte note = tuneNotes[step];
  unsigned long remaining = tuneStepMs - elapsed % tuneStepMs;
  if (note && remaining > MELODY_GAP_MS) {
    tone(BUZZER_PIN, pgm_read_word(&MIDI_HZ[note - 48]), remaining - MELODY_GAP_MS);
  } else {
    noTone(BUZZER_PIN);
  }
}

// Called every loop(): keeps the pattern going with millis(), no delay().
void updateAlert() {
  unsigned long now = millis();
  if (alertLevel == ALERT_MAX) {
    // Safety cap: the melody may not run unattended for more than 10 s.
    // With no new alert command in that time, drop to level 3.
    if (now - alertSince > ALERT_LEVEL4_CAP_MS) {
      setAlert(3);
      return;
    }
    if (manualBeepActive()) return;  // a buzzer_beep has the buzzer
    if (!alertToneOn) {
      playMelodyNote();  // resume after a buzzer_beep, at the same note
    } else if (now - melodyNoteStart >= melodyNoteMs) {
      melodyIndex = (melodyIndex + 1) % MELODY_LEN;  // loop the melody
      playMelodyNote();
    }
    return;
  }
  unsigned long period = ALERT_PERIOD_MS[alertLevel];
  if (period == 0 || manualBeepActive()) return;
  if (now - lastAlertBeat >= period) {
    lastAlertBeat = now;
    tone(BUZZER_PIN, ALERT_HZ, ALERT_BEEP_MS);
  }
}

void safeState() {
  setColor(false, false, false);
  setSegments(0);
  setAlert(0);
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

// alert:<n> with n a single digit 0-4; anything else is rejected.
bool alertArg(const char *command, byte &level) {
  static const char prefix[] = "alert:";
  const size_t n = sizeof(prefix) - 1;
  if (strncmp(command, prefix, n) != 0) return false;
  const char *a = command + n;
  if (strlen(a) != 1 || a[0] < '0' || a[0] > '0' + ALERT_MAX) return false;
  level = (byte)(a[0] - '0');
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

bool startTune(const char *command) {
  const size_t prefixLen = sizeof(TUNE_PREFIX) - 1;
  if (strncmp(command, TUNE_PREFIX, prefixLen) != 0) return false;
  const char *arg = command + prefixLen;
  byte notes[TUNE_STEPS];
  uint16_t tempo = 0;
  for (byte i = 0; i <= TUNE_STEPS; i++) {
    if (*arg < '0' || *arg > '9') return false;
    uint16_t value = 0;
    do {
      value = value * 10 + (*arg++ - '0');
      if (value > 500) return false;
    } while (*arg >= '0' && *arg <= '9');
    if (*arg++ != (i == TUNE_STEPS ? '\0' : ',')) return false;
    if (i == 0) {
      if (value < 100) return false;
      tempo = value;
    } else {
      if (value != 0 && (value < 48 || value > 96)) return false;
      notes[i - 1] = value;
    }
  }
  setAlert(0);
  memcpy(tuneNotes, notes, sizeof(notes));
  tuneStepMs = tempo;
  tuneStart = millis();
  tuneStep = TUNE_STEPS;
  updateTune();
  return true;
}

void handle(const char *command) {
  long value;
  bool r, g, b;
  byte digit;
  byte level;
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
    manualBeepMs = (unsigned long)min(value, (long)MAX_BEEP_MS);
    manualBeepStart = millis();
    alertToneOn = false;  // level 4 resumes in updateAlert() after the beep
    tuneStep = TUNE_STEPS;  // resume the current tune step if time remains
    tone(BUZZER_PIN, 1000, manualBeepMs);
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
  } else if (alertArg(command, level)) {
    setAlert(level);
  } else if (!startTune(command)) {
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
      if (lineLen && (!lineInvalid ||
          strncmp(line, TUNE_PREFIX, sizeof(TUNE_PREFIX) - 1) != 0)) handle(line);
      lineLen = 0;
      lineInvalid = false;
      lineHasCR = false;
    } else if (c == '\r') {
      lineInvalid |= lineHasCR;
      lineHasCR = true;
    } else {
      if (lineHasCR || c == '\0' || lineLen >= sizeof(line) - 1) lineInvalid = true;
      if (lineLen < sizeof(line) - 1) line[lineLen++] = c;
    }
  }

  int button = digitalRead(BUTTON_PIN);
  if (button != lastButton && millis() - lastButtonChange > 30) {
    lastButtonChange = millis();
    lastButton = button;
    sendButtonEvent(button == LOW ? 1 : 0);  // pressed pulls the pin LOW
  }

  updateAlert();
  updateTune();

  if (millis() - lastTelemetry >= TELEMETRY_EVERY_MS) {
    lastTelemetry = millis();
    sendDistance();
  }
}
