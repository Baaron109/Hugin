#Requires AutoHotkey v2.0
#SingleInstance Force
; The normal hotkey flood protection is temporarily paused only while the
; panel is being mouse-wheel scrolled, then automatically restored.
ScrollHotkeyOriginalInterval := A_HotkeyInterval

SetWinDelay(-1)
ProcessSetPriority("High")
DllCall("SetThreadDpiAwarenessContext", "Ptr", -4, "Ptr")

; ==============================================================================
; CONFIGURATION
; ==============================================================================

BodyRadius  := 45
GrabRadius  := 65
SleepIdleMs := 180000   ; Idle time before sleeping (3 minutes)

LightRawX := -0.65
LightRawY := -0.75
LightRawZ := 0.85

LightLen := Sqrt(
    LightRawX*LightRawX
    + LightRawY*LightRawY
    + LightRawZ*LightRawZ
)

LightX := LightRawX / LightLen
LightY := LightRawY / LightLen
LightZ := LightRawZ / LightLen

; ---- cursor light ----
; The light now comes from the mouse cursor. LightX/Y/Z above are only the
; starting values (and what you get if LightFollowCursor is false).
LightFollowCursor := true
LightInPlane      := 0.76   ; sideways strength when the cursor is far (old light was ~0.76)
LightNearDist     := 160    ; cursor closer than this px swings the light toward the front
LightEase         := 0.18   ; 0..1, lower = lazier light, higher = snappier
LightSX := LightX           ; smoothed sideways light (internal)
LightSY := LightY

; ---- light extras ----
BackRimStrength := 0.70     ; dim back-light on the edge AWAY from the cursor (0 = off)
GlintOn         := true     ; an occasional bright sparkle sweeping across the lit side
GlintEveryMs    := 14000    ; gap between sweeps
GlintDurMs      := 900      ; how long one sweep takes
GlintStrength   := 0.55
LightGlintPos   := -9.0     ; (internal) sweep position, -9 = idle
EyeGlintOn      := true     ; tiny catch-light in the pupil, on the side facing the cursor
EyeGlintColor   := 0x505050 ; catch-light colour, normal RGB hex like CSS (0xFFFFFF white, 0xFFE9A8 warm, 0x9FE8FF icy)

RimStrength := 0.15

; Organic light variation: a slow global flicker plus finer per-cell noise.
LightFlickerStrength := 0.075
LightNoiseStrength   := 0.095

; ---- interaction tuning ----
PetSlowSpeed   := 7        ; cursor px/frame at or below this, over him = petting
PetNeedFrames  := 45       ; frames of petting before he melts into it (~0.75 s)
JabSpeed       := 26       ; cursor px/frame above this, over him = a jab
JabsToAnnoy    := 5        ; jabs within ~2 s that make him annoyed
FlingMinSpeed  := 12       ; release speed (px/frame) that counts as a throw
FlingMaxSpeed  := 42
BounceDamping  := 0.78     ; speed kept after hitting a screen edge
DoubleClickMs  := 380
HideSeekMinMs  := 70000    ; random gap between hide-and-seek rounds
HideSeekMaxMs  := 160000
WeatherPollMs  := 240000   ; how often to ask the backend about rain (4 min)
DuePollMs      := 5000     ; how often to ask the backend for due reminders/timers/alarms
ReminderAwakeUntil := 0    ; keeps him from dozing off right after announcing a reminder


; ==============================================================================
; PYTHON BACKEND AUTO-START
; ==============================================================================

BackendPID := 0
BackendMisses := 0
BackendHealthRequest := 0
BackendHealthBusy := false
BackendRestarting := false
BackendRecovering := false
ChatRequest := 0
ChatRequestPurpose := ""
ChatRequestBusy := false
DueRequest := 0
DueRequestBusy := false

pythonPath := A_ScriptDir "\venv\Scripts\pythonw.exe"
backendPath := A_ScriptDir "\backend.py"

if !FileExist(pythonPath)
    pythonPath := "pythonw.exe"

if !FileExist(backendPath) {
    MsgBox("Could not find backend.py.`n`nExpected location:`n" backendPath)
    ExitApp()
}

StartBackend() {
    global BackendPID, pythonPath, backendPath, BackendRestarting
    if (BackendRestarting)
        return false
    BackendRestarting := true
    try {
        Run(
            '"' pythonPath '" "' backendPath '"',
            A_ScriptDir,
            "Hide",
            &newPID
        )
        BackendPID := newPID
        BackendRestarting := false
        return true
    } catch Error as e {
        BackendRestarting := false
        BackendPID := 0
        OutputDebug("Observer: backend start failed: " e.Message)
        return false
    }
}

if !StartBackend() {
    MsgBox("Could not start the Python backend. Check your Python environment and backend.py.")
    ExitApp()
}

; ==============================================================================
; MONITOR
; ==============================================================================

MonitorGetWorkArea(
    1,
    &WorkLeft,
    &WorkTop,
    &WorkRight,
    &WorkBottom
)

ScreenW := WorkRight - WorkLeft
ScreenH := WorkBottom - WorkTop

BoundLeft   := WorkLeft + 60
BoundTop    := WorkTop + 60
BoundRight  := WorkRight - 60
BoundBottom := WorkBottom - 60


; ==============================================================================
; MAIN CREATURE GUI
; ==============================================================================

PetGui := Gui("+AlwaysOnTop -Caption +ToolWindow +E0x80000 -DPIScale")
PetGui.Show("x0 y0 w100 h100 NoActivate")

Hwnd := PetGui.Hwnd


; ==============================================================================
; GDI SETUP
; ==============================================================================

hDC := DllCall("GetDC", "Ptr", 0, "Ptr")
mDC := DllCall("CreateCompatibleDC", "Ptr", hDC, "Ptr")

LogPixelsY := DllCall(
    "GetDeviceCaps",
    "Ptr", hDC,
    "Int", 90,
    "Int"
)

FontHeight := -DllCall(
    "MulDiv",
    "Int", 10,
    "Int", LogPixelsY,
    "Int", 72,
    "Int"
)

; CREATURE FONT
hCreatureFont := DllCall(
    "CreateFontW",
    "Int", FontHeight,
    "Int", 0,
    "Int", 0,
    "Int", 0,
    "Int", 700,
    "UInt", 0,
    "UInt", 0,
    "UInt", 0,
    "UInt", 1,
    "UInt", 0,
    "UInt", 0,
    "UInt", 5,
    "UInt", 0,
    "Str", "Bytesized",
    "Ptr"
)

; DIALOGUE PANEL FONT
hPanelFont := DllCall(
    "CreateFontW",
    "Int", FontHeight + 2,
    "Int", 0,
    "Int", 0,
    "Int", 0,
    "Int", 650,
    "UInt", 0,
    "UInt", 0,
    "UInt", 0,
    "UInt", 1,
    "UInt", 0,
    "UInt", 0,
    "UInt", 5,
    "UInt", 0,
    "Str", "Consolas",
    "Ptr"
)

oFont := DllCall(
    "SelectObject",
    "Ptr", mDC,
    "Ptr", hCreatureFont,
    "Ptr"
)

sz := Buffer(8, 0)

DllCall(
    "GetTextExtentPoint32W",
    "Ptr", mDC,
    "Str", "##########",
    "Int", 10,
    "Ptr", sz
)

CharW := Ceil(NumGet(sz, 0, "Int") / 10.0)
CharH := Float(NumGet(sz, 4, "Int"))

CellW := CharW + 2
CellH := CharH + 2

GridCols := Ceil(ScreenW / CharW)
GridRows := Ceil(ScreenH / CharH)


; ==============================================================================
; GLYPH CACHE
; ==============================================================================

; ==============================================================================
; COLOUR PALETTES
; Written in normal RGB hex (like CSS). PalRef() converts to what GDI wants.
;   sh[1..5] = body shades, brightest -> darkest  (glyphs  O  0  @  :  ·)
;   bg       = dark background behind the glyphs / dialogue text
;   hi       = light accent (input line, speech bubble)
; The swatch you click in the dialogue panel is shade 2 of each palette.
; To add one, copy a MakePalette(...) line below - the picker grows to fit.
; ==============================================================================

PalRef(rgb) => ((rgb & 0xFF) << 16) | (rgb & 0xFF00) | ((rgb >> 16) & 0xFF)

MakePalette(name, s1, s2, s3, s4, s5, bg, hi) {
    return {
        name: name,
        sh: [PalRef(s1), PalRef(s2), PalRef(s3), PalRef(s4), PalRef(s5)],
        bg: PalRef(bg),
        hi: PalRef(hi),
        sw: PalRef(s2)
    }
}

Palettes := [
    ; ORIGINAL DEFAULT — UNCHANGED
    MakePalette("Sage",       0xCCD5AE, 0x94A38B, 0x63826B, 0x586F53, 0x3D4F3A, 0x1A211B, 0xFEF9E1),

    ; GOLDEN YELLOW AND BROWN
    MakePalette("Honey",      0xF7E1A1, 0xE5BE5C, 0xC0922F, 0x8A6726, 0x52401F, 0x1B150B, 0xFFF6DC),

    ; WARM EARTHY TONES
    MakePalette("Terracotta", 0xF2C6A0, 0xD98F70, 0xB96552, 0x87483F, 0x4E2D32, 0x1D1116, 0xFCE8D5),

    ; DEEP CRIMSON AND WINE
    MakePalette("Cherry",     0xF2A9B0, 0xD9546A, 0xA8284A, 0x751C3A, 0x441328, 0x180A12, 0xFCE3E8),

    ; CLEAN WHITE / BRIGHT (low contrast, light overall)
    MakePalette("Snow",       0xFFFFFF, 0xF3F5F8, 0xE2E6EC, 0xCBD1DA, 0xAEB5C0, 0x2A2E35, 0xFFFFFF),

    ; NEUTRAL CHARCOAL (mostly dark, bright highlight only)
    MakePalette("Charcoal",   0xE6E6E8, 0x5C5C62, 0x3E3E43, 0x2C2C30, 0x1E1E21, 0x0A0A0B, 0xE6E6E8)
]

; remembered between runs
SettingsFile := A_ScriptDir "\observer_settings.ini"

PalIdx := 1

; dialogue text selection state (a press only becomes a selection once dragged)
SelectionActive   := false
SelectionDragging := false
SelectionPending  := false

savedPal := IniRead(SettingsFile, "Appearance", "Palette", "Sage")

for i, pal in Palettes {
    if (pal.name = savedPal)
        PalIdx := i
}

PanelBg := Palettes[PalIdx].bg

Glyphs := []
LimbGlyphs := []
SidebarGlyphs := []

BuildPaletteGlyphs()

EyeWhiteGlyph := CreateGlyphBitmap(
    " ",
    0x00E1F9FE,
    255,
    hCreatureFont,
    CellW,
    CellH,
    0xE1F9FE,
    255
)

PupilGlyph := CreateGlyphBitmap(
    " ",
    0x00101010,
    255,
    hCreatureFont,
    CellW,
    CellH,
    0x101010,
    255
)

; Solid block in the catch-light colour (only a 4x4 corner of it is ever drawn).
EyeGlintGlyph := CreateGlyphBitmap(
    " ",
    PalRef(EyeGlintColor),
    255,
    hCreatureFont,
    CellW,
    CellH,
    PalRef(EyeGlintColor),
    255
)

; ==============================================================================
; UMBRELLA GLYPH CACHE (Opaque pupil-black background + light grey shading)
; ==============================================================================

UmbGlyphs := []

UmbSpecs := [
    {ch: "O", col: 0x00E8E8E8},   ; 1: bright highlight (top-left)
    {ch: "0", col: 0x00B8B8B8},   ; 2: light grey
    {ch: "@", col: 0x00888888},   ; 3: mid grey
    {ch: ":", col: 0x00606060},   ; 4: dark grey
    {ch: "·", col: 0x00404040}    ; 5: shadow rim
]

for spec in UmbSpecs {
    UmbGlyphs.Push(
        CreateGlyphBitmap(
            spec.ch,
            spec.col,
            255,
            hCreatureFont,
            CellW,
            CellH,
            0x101010,   ; exact same black as PupilGlyph
            255         ; fully opaque
        )
    )
}

UmbPoleGlyph := CreateGlyphBitmap(
    "|",
    0x00B8B8B8,
    255,
    hCreatureFont,
    CellW,
    CellH,
    0x101010,
    255
)

; ==============================================================================
; SIDEBAR ASCII GRADIENT SETUP
; ==============================================================================

SidebarGui := Gui("+AlwaysOnTop -Caption +ToolWindow +E0x80000 -DPIScale")
SidebarGui.Show("x0 y0 w20 h220 NoActivate")

SidebarHwnd := SidebarGui.Hwnd

SidebarDC := DllCall(
    "CreateCompatibleDC",
    "Ptr",
    hDC,
    "Ptr"
)

; Bitmap dimensions now match the sidebar rendering height.

SidebarBI := CreateDIBHeader(40, 220)

SidebarBits := 0

SidebarBM := DllCall(
    "CreateDIBSection",
    "Ptr", SidebarDC,
    "Ptr", SidebarBI,
    "UInt", 0,
    "Ptr*", &SidebarBits,
    "Ptr", 0,
    "UInt", 0,
    "Ptr"
)

oSidebarBM := DllCall(
    "SelectObject",
    "Ptr", SidebarDC,
    "Ptr", SidebarBM,
    "Ptr"
)


; ==============================================================================
; FRAME BUFFER
; ==============================================================================

MaxBufW := 1200
MaxBufH := 1200

FrameDC := DllCall(
    "CreateCompatibleDC",
    "Ptr",
    hDC,
    "Ptr"
)

FrameBI := CreateDIBHeader(MaxBufW, MaxBufH)

FrameBits := 0

FrameBM := DllCall(
    "CreateDIBSection",
    "Ptr", FrameDC,
    "Ptr", FrameBI,
    "UInt", 0,
    "Ptr*", &FrameBits,
    "Ptr", 0,
    "UInt", 0,
    "Ptr"
)

oFrameBM := DllCall(
    "SelectObject",
    "Ptr", FrameDC,
    "Ptr", FrameBM,
    "Ptr"
)

ptSrc := Buffer(8, 0)
ptDst := Buffer(8, 0)
szWin := Buffer(8, 0)
blend := Buffer(4, 0)

NumPut("UChar", 0, blend, 0)
NumPut("UChar", 0, blend, 1)
NumPut("UChar", 255, blend, 2)
NumPut("UChar", 1, blend, 3)


; ==============================================================================
; CREATURE POSITION AND PHYSICS
; ==============================================================================

CenterX := WorkLeft + (ScreenW / 2)
CenterY := WorkTop + (ScreenH / 2)

VelX := 0.0
VelY := 0.0

TargetX := CenterX
TargetY := CenterY

IsGrabbed := false

GrabOffsetX := 0.0
GrabOffsetY := 0.0

PrevMouseX := 0
PrevMouseY := 0

TickCount := 0

mx := 0
my := 0


; ==============================================================================
; LIMBS
; ==============================================================================

Limbs := []

LimbConfigs := [
    {offsetX: -BodyRadius + 8, offsetY: 10, restLen: 38},
    {offsetX: BodyRadius - 8, offsetY: 10, restLen: 38},
    {offsetX: -BodyRadius + 18, offsetY: BodyRadius - 5, restLen: 42},
    {offsetX: BodyRadius - 18, offsetY: BodyRadius - 5, restLen: 42}
]

for cfg in LimbConfigs {

    startX := CenterX + cfg.offsetX
    startY := CenterY + cfg.offsetY

    tipX := startX
    tipY := startY + cfg.restLen

    Limbs.Push({
        cfg: cfg,
        x: tipX,
        y: tipY,
        px: tipX,
        py: tipY
    })
}


; ==============================================================================
; CREATURE DIALOGUE (the creature itself morphs into the panel)
; ==============================================================================

IsTyping := false
ih := ""

Msgs := []
HistLines := []
TypedText := ""
ScrollOff := 0
Thinking := false
ClearConfirm := false   ; inline yes/no confirmation for clearing the dialogue

TextGlyphs := Map()
SelectedTextGlyphs := Map()
RuleGlyphs := Map()  ; cached pixel-drawn horizontal rules
TextKindCols := [
    0x00AED5CC,   ; 1 creature text
    0x008BA394,   ; 2 your text
    0x00536F58,   ; 3 dividers / dim
    0x00AED5CC,   ; 4 title
    0x00E1F9FE    ; 5 input line
]

PanelCols := Min(56, Floor((ScreenW - 32) / CharW), Floor((MaxBufW - 80) / CharW))
PanelPad := 1           ; extra blank rows added to the bottom of the panel
PanelRows := Min(34, Floor((ScreenH - 32) / CharH), Floor((MaxBufH - 80) / CharH)) + PanelPad
PanelCol0 := 3          ; grid column where the panel starts (1-based)
PanelRow0 := 2

PanelFinalCx := WorkLeft + (PanelCol0 - 1) * CharW + PanelCols * CharW / 2
PanelFinalCy := WorkTop + (PanelRow0 - 1) * CharH + PanelRows * CharH / 2

PanelOn := false        ; panel mode active (blob rendering replaces normal render)
PanelTarget := 0        ; 1 = open, 0 = closed
PanelM := 0.0           ; width spring   (0 = creature, 1 = panel)
PanelV := 0.0
PanelM2 := 0.0          ; height spring (lags slightly -> squash & stretch)
PanelV2 := 0.0
PanelSettled := false
PanelDirty := true
PanelLastCursor := -1
PanelPrevL := false     ; left button state last frame (for click detection)

; ---- palette picker: solid colour blocks along the bottom of the panel ----
; Coordinates are panel text columns/rows (same system the text layout uses).
SwatchGlyphs := Map()
SwatchRaise := 0        ; rows to lift the palette up from the panel bottom (0 = bottom)
; Box width / gap are chosen so the leftover space is even -> exactly centred,
; leaving room for a 1-cell dark backdrop margin around the boxes.
SwatchGap := 1
SwatchW := 2
for gap in [1, 2] {
    SwatchGap := gap
    SwatchW := Min(6, Max(2, (PanelCols - 8 + gap) // Palettes.Length - gap))
    if (Mod(PanelCols - 6 - (Palettes.Length * SwatchW + (Palettes.Length - 1) * gap), 2) = 0)
        break
}
SwatchTotal := Palettes.Length * SwatchW + (Palettes.Length - 1) * SwatchGap
SwatchC0 := 4 + Max(0, (PanelCols - 6 - SwatchTotal) // 2)   ; centred under the text

; ==============================================================================
; INTERACTION / MOOD STATE  (neutral values = the creature exactly as before)
; ==============================================================================

Beh := {
    mode: "", modeStart: 0, modeUntil: 0, still: false, noGrab: false,
    sx: 1.0, sy: 1.0, svx: 0.0, svy: 0.0, poseX: 1.0, poseY: 1.0,
    eyeOpen: 1.0, eyeR: 22.0, pupilR: 8.0, pupilOff: 8.0, arc: 0.0, tuck: 1.0,
    pet: 0, jab: 0, jabTick: 0, lastJab: 0, fleeUntil: 0,
    downTick: 0, downX: 0, downY: 0, mvx: 0.0, mvy: 0.0, lastClick: 0,
    msp: 0.0, lastMx: 0, lastMy: 0, prevL: false, bounces: 0,
    mood: "day", moodForce: "", moodCheck: 0, speed: 1.0,
    nextBlink: 0, blinkUntil: 0, nextYawn: 0, yawnUntil: 0,
    nextHop: 0, nextGrumble: 0, kick2: 0,
    hopping: false, hopV: 0.0, hopOff: 0.0,
    sleepGrace: 0,
    bubble: "", bubbleKind: 4, bubbleUntil: 0,
    raining: false, rainForce: false, stormy: false, windy: false,
    thunderForce: false, windForce: false, lightningUntil: 0, nextLightning: 0,
    lightningX: 0.0, lightningY: 0.0, lightningSide: 1, lightningStart: 0, bolt: 0,
    clockStart: 0, clockUntil: 0,
    hp: 0.0, hpV: 0.0, lastBob: 0, beatMs: 520.0,
    windShelterOn: false, windShelterX: 0.0, windShelterY: 0.0, windShelterSide: 0,
    umb: 0.0, umbN: 0, cvC: 0.0, hX: 0.0, hY: 0.0, cvL: 0.0, cvR: 0.0, cvT: 0.0,
    shelterOn: false, shelterL: 0, shelterT: 0, shelterR: 0, shelterB: 0,
    nextHide: 0, hsHwnd: 0, hsSide: 1, hsY: 0.0, hsPhase: 0, hsUntil: 0, hsPeeks: 0,
    clipOn: false, clipL: 0, clipT: 0, clipR: 0, clipB: 0,
    pad: 0
}

Beh.nextHide := A_TickCount + Random(HideSeekMinMs, HideSeekMaxMs)
Beh.nextHop := A_TickCount + Random(9000, 18000)
Beh.nextGrumble := A_TickCount + Random(14000, 28000)
Beh.nextBlink := A_TickCount + Random(3500, 8000)
Beh.nextYawn := A_TickCount + Random(40000, 90000)

; Music listening: headphones + head bob. See the MUSIC section further down.
Music := {
    on: false, hits: 0, lastSeen: 0, audibleUntil: 0, nextScan: 0, nextInit: 0,
    meter: 0, mgr: 0, avg: 0.0, prev: 0.0, lastBeat: 0, noteSide: 1
}
MusicEnabled := true
MusicBrowserAnyAudio := false   ; true = ANY audio in a browser counts as music (videos too)
YtMusicCache := Map()      ; YouTube title -> "music" / "other" (answers from the backend)
YtMusicNextTry := 0
MediaNextTry := 0           ; Windows media-session lookups (Spotify, Apple Music, browsers ...)
MediaLast := ""

Parts := []
PropGlyphs := Map()

; prop colours (COLORREF): 1 body, 2 soft, 3 dim, 4 white, 5 rain blue, 6 pink, 7 amber
; 10 lightning core (bright yellow), 11 lightning glow (amber), 12 headphone band, 13 headphone cups, 12 lightning outer haze
PropCols := [0x00AED5CC, 0x008BA394, 0x00536F58, 0x00E1F9FE, 0x00D0A87A, 0x008A7AE0, 0x0050B4E8, 0x00141414, 0x00606060, 0x0070F0FF, 0x0020B4F0, 0x00D2D2D2, 0x00150F0F]

ApplyPaletteTables()    ; point text + prop colours at the saved palette

; ==============================================================================
; HOME MINIMISATION STATE
; ==============================================================================

HomeHoldStart := 0
HomeHandled := false
HomeHoldDuration := 800

FlightState := 0

SavedX := CenterX
SavedY := CenterY

FlightSpeed := 28

TargetBarX := WorkRight - 16
TargetBarY := WorkTop + 150

SidebarAnimProgress := 0.0


; ==============================================================================
; EXIT CLEANUP
; ==============================================================================

OnExit(CleanupGDI)


; ==============================================================================
; HOTKEYS
; ==============================================================================

$Esc:: {
    global PanelOn, PanelTarget

    if (PanelOn && PanelTarget = 1) {
        StartSpeechClose()
        return
    }
    Send "{Esc}"
}

#HotIf PanelSettled
Enter::SendDialogue()
NumpadEnter::SendDialogue()
^v::PasteIntoPanel()
^c::CopySelectedDialogue()
#HotIf PanelSettled && MouseOverPanel()
WheelUp::PanelWheelScroll(3)
WheelDown::PanelWheelScroll(-3)
#HotIf

; ==============================================================================
; PYTHON BACKEND COMMUNICATION BRIDGE
; ==============================================================================

BackendReady := false

CheckBackend() {
    global BackendReady
    try {
        whr := ComObject("WinHttp.WinHttpRequest.5.1")
        whr.SetTimeouts(500, 500, 1000, 1500)
        whr.Open("GET", "http://127.0.0.1:8765/health", false)
        whr.Send()
        BackendReady := (whr.Status = 200)
    } catch {
        BackendReady := false
    }
}

WaitForBackend() {
    global BackendReady
    attempts := 0
    while (attempts < 180) {
        CheckBackend()
        if (BackendReady)
            return true
        attempts++
        Sleep(1000)
    }
    return false
}

; All user-facing requests are asynchronous: no network wait on the animation thread.
StartCreatureRequest(userText, purpose := "chat") {
    global ChatRequest, ChatRequestPurpose, ChatRequestBusy, BackendReady, Thinking
    if (ChatRequestBusy)
        return false
    try {
        whr := ComObject("WinHttp.WinHttpRequest.5.1")
        whr.SetTimeouts(3000, 3000, 10000, 30000)
        whr.Open("POST", "http://127.0.0.1:8765", true)
        whr.SetRequestHeader("Content-Type", "text/plain; charset=utf-8")
        ChatRequest := whr
        ChatRequestPurpose := purpose
        ChatRequestBusy := true
        whr.Send(userText)
        SetTimer(PollCreatureRequest, 40)
        return true
    } catch Error as e {
        ChatRequest := 0
        ChatRequestPurpose := ""
        ChatRequestBusy := false
        BackendReady := false
        if (purpose = "chat") {
            Thinking := false
            AppendDialogueMessage("observer", "I couldn't reach my backend. I'm checking it and will try to restart it if needed.")
        }
        RequestBackendRecovery()
        return false
    }
}

PollCreatureRequest() {
    global ChatRequest, ChatRequestPurpose, ChatRequestBusy, BackendReady, Thinking
    if (!ChatRequestBusy || !IsObject(ChatRequest)) {
        SetTimer(PollCreatureRequest, 0)
        return
    }
    try {
        if (!ChatRequest.WaitForResponse(0))
            return
        status := ChatRequest.Status
        reply := (status = 200) ? ChatRequest.ResponseText : "Backend error: HTTP " status
        purpose := ChatRequestPurpose
        ChatRequest := 0
        ChatRequestPurpose := ""
        ChatRequestBusy := false
        SetTimer(PollCreatureRequest, 0)
        BackendReady := (status = 200)
        if (purpose = "briefing") {
            ShowSpeechBubble(reply, true)
        } else {
            Thinking := false
            isBriefingReply := InStr(reply, "[[OBSERVER_BRIEFING_RULE_V1]]") > 0
            AppendDialogueMessage("observer", reply, isBriefingReply)
        }
    } catch {
        purpose := ChatRequestPurpose
        ChatRequest := 0
        ChatRequestPurpose := ""
        ChatRequestBusy := false
        SetTimer(PollCreatureRequest, 0)
        BackendReady := false
        if (purpose = "chat") {
            Thinking := false
            AppendDialogueMessage("observer", "I lost my connection. I'm checking the backend.")
        }
        RequestBackendRecovery()
    }
}

; A failed chat transport triggers an immediate health probe instead of
; waiting for the regular 30-second monitor. Seed one miss so that a failed
; probe reaches the existing two-miss restart threshold.
RequestBackendRecovery() {
    global BackendMisses
    if (BackendMisses < 1)
        BackendMisses := 1
    StartBackendHealthCheck()
}

StartBackendHealthCheck() {
    global BackendHealthRequest, BackendHealthBusy
    if (BackendHealthBusy)
        return
    try {
        whr := ComObject("WinHttp.WinHttpRequest.5.1")
        whr.SetTimeouts(500, 500, 1000, 1500)
        whr.Open("GET", "http://127.0.0.1:8765/health", true)
        BackendHealthRequest := whr
        BackendHealthBusy := true
        whr.Send()
        SetTimer(FinishBackendHealthCheck, 100)
    } catch {
        BackendHealthRequest := 0
        BackendHealthBusy := false
        HandleBackendHealthFailure()
    }
}

FinishBackendHealthCheck() {
    global BackendHealthRequest, BackendHealthBusy, BackendReady, BackendMisses, BackendRecovering
    if (!BackendHealthBusy || !IsObject(BackendHealthRequest)) {
        SetTimer(FinishBackendHealthCheck, 0)
        return
    }
    try {
        if (!BackendHealthRequest.WaitForResponse(0))
            return
        ok := (BackendHealthRequest.Status = 200)
        BackendHealthRequest := 0
        BackendHealthBusy := false
        SetTimer(FinishBackendHealthCheck, 0)
        if (ok) {
            BackendReady := true
            BackendMisses := 0
            if (BackendRecovering) {
                BackendRecovering := false
                AppendDialogueMessage("observer", "I'm back! Sorry about that.")
            }
        } else {
            HandleBackendHealthFailure()
        }
    } catch {
        BackendHealthRequest := 0
        BackendHealthBusy := false
        SetTimer(FinishBackendHealthCheck, 0)
        HandleBackendHealthFailure()
    }
}

HandleBackendHealthFailure() {
    global BackendReady, BackendMisses, BackendPID, BackendRecovering
    BackendReady := false
    BackendMisses++
    if (BackendMisses < 2)
        return
    if (BackendPID && ProcessExist(BackendPID)) {
        try ProcessClose(BackendPID)
    }
    BackendPID := 0
    if StartBackend() {
        BackendMisses := 0
        BackendRecovering := true
        AppendDialogueMessage("observer", "One second... I fainted, but I'm restarting my backend.")
        SetTimer(MonitorBackend, -1500)
    }
}

MonitorBackend() {
    StartBackendHealthCheck()
    SetTimer(MonitorBackend, -30000)
}


; ==============================================================================
; MAIN LOOP
; ==============================================================================

SetTimer(UpdateLoop, 16)
SetTimer(MonitorBackend, -30000)

; Wait for the backend before requesting the morning briefing.

SetTimer(ShowMorningBriefing, -1000)
SetTimer(PollWeather, -15000)
SetTimer(PollDueReminders, -20000)


ShowMorningBriefing() {

    if !WaitForBackend() {

        ShowSpeechBubble(
            "My Python backend hasn't started yet."
        )

        return
    }

    StartCreatureRequest("__MORNING__", "briefing")
}


; ==============================================================================
; MAIN UPDATE LOOP
; ==============================================================================

UpdateLoop() {
    global PanelOn, PanelDirty

    global CenterX, CenterY, VelX, VelY
    global TargetX, TargetY
    global IsGrabbed, GrabOffsetX, GrabOffsetY
    global PrevMouseX, PrevMouseY
    global TickCount, mx, my, Limbs

    global FlightState, FlightSpeed
    global SavedX, SavedY, TargetBarX, TargetBarY

    global WorkRight, WorkTop, WorkLeft, WorkBottom

    global DragHasHeading, DragLastHeading
    global DragTurn, DragPathLength
    global DragStartMouseX, DragStartMouseY

    global SidebarAnimProgress, SidebarGui, SidebarHwnd

    global IsTyping, LastSign, ShakeReversals

    global BodyRadius
    global BoundLeft, BoundRight
    global BoundTop, BoundBottom

    TickCount++

    CoordMode("Mouse", "Screen")

    MouseGetPos(&mx, &my)

    HandleHomeButton()

    lButtonDown := GetKeyState("LButton", "P")

    mouseVx := mx - PrevMouseX
    mouseVy := my - PrevMouseY

    distToMouse := Hypot(
        mx - CenterX,
        my - CenterY
    )


    ; ======================================================================
    ; NORMAL CREATURE MOVEMENT
    ; ======================================================================

    if (PanelOn)
        IsGrabbed := false

    if (FlightState = 0 && !PanelOn) {

        if (lButtonDown && !IsGrabbed) {

            if (distToMouse < BodyRadius * 1.3 && Beh.mode != "hide" && !Beh.noGrab) {

                IsGrabbed := true
                OnGrabStart()

                GrabOffsetX := CenterX - mx
                GrabOffsetY := CenterY - my

                DragStartMouseX := mx
                DragStartMouseY := my

                DragLastHeading := 0
                DragHasHeading := false

                DragTurn := 0.0
                DragPathLength := 0.0

                ShakeReversals := 0
                LastSign := 0
            }
        }

        else if (!lButtonDown && IsGrabbed) {

            ; Clockwise circle gesture.

            if (
                DragTurn > 5.2
                && DragPathLength > 150
                && Hypot(
                    mx - DragStartMouseX,
                    my - DragStartMouseY
                ) < DragPathLength * 0.35
            ) {

                ShowClock()
            }

            if (!OnGrabRelease()) {
                VelX := Clamp(mouseVx * 0.8, -30, 30)
                VelY := Clamp(mouseVy * 0.8, -30, 30)
            }

            IsGrabbed := false
        }

        if (IsGrabbed) {

            Beh.mvx := Beh.mvx * 0.55 + mouseVx * 0.45
            Beh.mvy := Beh.mvy * 0.55 + mouseVy * 0.45

            movement := Hypot(mouseVx, mouseVy)

            if (movement > 2) {

                heading := ATan2(mouseVy, mouseVx)

                if (DragHasHeading) {

                    angleChange := heading - DragLastHeading

                    while (angleChange > 3.14159)
                        angleChange -= 6.28318

                    while (angleChange < -3.14159)
                        angleChange += 6.28318

                    DragTurn += angleChange
                }

                DragLastHeading := heading
                DragHasHeading := true

                DragPathLength += movement

                ; Shake gesture detection.

                if (Abs(mouseVx) > 4) {

                    currentSign := (mouseVx > 0) ? 1 : -1

                    if (LastSign != 0 && currentSign != LastSign)
                        ShakeReversals++

                    LastSign := currentSign
                }

                ; Trigger chat input.

                if (ShakeReversals >= 4) {

                    IsGrabbed := false

                    ToggleDialoguePanel()
                    
                    ShakeReversals := 0
                    LastSign := 0
                }
            }

            targetX := Clamp(
                mx + GrabOffsetX,
                BoundLeft,
                BoundRight
            )

            targetY := Clamp(
                my + GrabOffsetY,
                BoundTop,
                BoundBottom
            )

            VelX := targetX - CenterX
            VelY := targetY - CenterY

            CenterX := targetX
            CenterY := targetY
        }

        else if (Beh.mode = "fling")
            FlingStep()

        else if (Beh.mode = "hide")
            HideStep()

        else if (Beh.still) {

            VelX *= 0.80
            VelY *= 0.80

            CenterX += VelX
            CenterY += VelY
        }

        else if (Beh.windShelterOn) {

            ; Huddle just outside the chosen side of the open window.
            VelX += (Beh.windShelterX - CenterX) * 0.004
            VelY += (Beh.windShelterY - CenterY) * 0.003
            VelX *= 0.78
            VelY *= 0.82
            CenterX += VelX
            CenterY += VelY
            CenterX := Clamp(CenterX, BoundLeft, BoundRight)
            CenterY := Clamp(CenterY, BoundTop, BoundBottom)
        }

        else if (Beh.shelterOn) {

            ; Confined slow wandering just below the top of the un-maximised window
            minSX := Beh.shelterL + BodyRadius + 15
            maxSX := Beh.shelterR - BodyRadius - 15
            if (maxSX < minSX) {
                minSX := (Beh.shelterL + Beh.shelterR) / 2
                maxSX := minSX
            }

            minSY := Beh.shelterT + BodyRadius + 12
            maxSY := Min(Beh.shelterB - BodyRadius - 48, minSY + 45)
            if (maxSY < minSY)
                maxSY := minSY

            if (
                Mod(TickCount, 180) == 0
                || Hypot(TargetX - CenterX, TargetY - CenterY) < 25
                || TargetX < minSX || TargetX > maxSX
                || TargetY < minSY || TargetY > maxSY
            ) {
                TargetX := Random(Round(minSX), Round(maxSX))
                TargetY := Random(Round(minSY), Round(maxSY))
            }

            steerX := (TargetX - CenterX) * 0.0020
            steerY := (TargetY - CenterY) * 0.0020

            VelX += (steerX + Sin(TickCount * 0.03) * 0.05) * Beh.speed * 0.45
            VelY += (steerY + Cos(TickCount * 0.04) * 0.04) * Beh.speed * 0.45

            VelX *= 0.88
            VelY *= 0.88

            CenterX += VelX
            CenterY += VelY

            ; Softly nudge back inside shelter bounds if the window moves/shrinks
            if (CenterX < minSX) {
                CenterX += (minSX - CenterX) * 0.12
                VelX := Max(0.0, VelX)
            } else if (CenterX > maxSX) {
                CenterX += (maxSX - CenterX) * 0.12
                VelX := Min(0.0, VelX)
            }

            if (CenterY < minSY) {
                CenterY += (minSY - CenterY) * 0.15
                VelY := Max(0.0, VelY)
            } else if (CenterY > maxSY) {
                CenterY += (maxSY - CenterY) * 0.12
                VelY := Min(0.0, VelY)
            }
        }

        else {

            if (
                Mod(TickCount, 180) == 0
                || Hypot(
                    TargetX - CenterX,
                    TargetY - CenterY
                ) < 70
            ) {

                TargetX := Random(
                    BoundLeft + 100,
                    BoundRight - 100
                )

                TargetY := Random(
                    BoundTop + 100,
                    BoundBottom - 100
                )
            }

            steerX := (TargetX - CenterX) * 0.0015
            steerY := (TargetY - CenterY) * 0.0015

            VelX += (steerX + Sin(TickCount * 0.04) * 0.12) * Beh.speed
            VelY += (steerY + Cos(TickCount * 0.05) * 0.12) * Beh.speed

            VelX *= 0.92
            VelY *= 0.92

            CenterX += VelX
            CenterY += VelY
        }
    }


    ; ======================================================================
    ; FLYING TO SIDEBAR
    ; ======================================================================

    else if (FlightState = 1) {

        dx := TargetBarX - CenterX
        dy := TargetBarY - CenterY

        dist := Hypot(dx, dy)

        if (dist > FlightSpeed) {

            CenterX += (dx / dist) * FlightSpeed
            CenterY += (dy / dist) * FlightSpeed

        } else {

            CenterX := TargetBarX
            CenterY := TargetBarY

            FlightState := 2

            PetGui.Hide()

            SidebarAnimProgress := 0.0

            SidebarGui.Show(
                "NA x" (WorkRight - 16)
                " y" (WorkTop + 150)
                " w20 h220"
            )
        }
    }


    ; ======================================================================
    ; MINIMIZED
    ; ======================================================================

    else if (FlightState = 2) {

        if (SidebarAnimProgress < 1.0) {

            SidebarAnimProgress += 0.08

            if (SidebarAnimProgress > 1.0)
                SidebarAnimProgress := 1.0
        }

        RenderSidebar()
    }


    ; ======================================================================
    ; FLYING BACK
    ; ======================================================================

    else if (FlightState = 3) {

        SidebarAnimProgress -= 0.1

        if (SidebarAnimProgress <= 0.0) {

            SidebarAnimProgress := 0.0

            SidebarGui.Hide()

        } else {

            RenderSidebar()
        }

        dx := SavedX - CenterX
        dy := SavedY - CenterY

        dist := Hypot(dx, dy)

        if (dist > FlightSpeed) {

            CenterX += (dx / dist) * FlightSpeed
            CenterY += (dy / dist) * FlightSpeed

        } else {

            CenterX := SavedX
            CenterY := SavedY

            VelX := 0
            VelY := 0

            FlightState := 0
        }
    }


    ; ======================================================================
    ; LIMB PHYSICS
    ; ======================================================================

    if (FlightState != 2) {

        for limb in Limbs {

            attachX := CenterX + limb.cfg.offsetX
            attachY := CenterY + limb.cfg.offsetY

            vx := (limb.x - limb.px) * 0.92
            vy := (limb.y - limb.py) * 0.92 + 0.25

            ; umbrella hand: soft pull up beside the head, so it still sways
            if (A_Index = 2 && Beh.umb > 0.02) {
                vx += (attachX + 12 - limb.x) * 0.045 * Beh.umb
                vy += (attachY - 34 - limb.y) * 0.045 * Beh.umb - 0.25 * Beh.umb
            }

            limb.px := limb.x
            limb.py := limb.y

            limb.x += vx
            limb.y += vy

            dx := limb.x - attachX
            dy := limb.y - attachY

            d := Hypot(dx, dy)

            if (d > 0.001) {

                error := (limb.cfg.restLen * Beh.tuck - d) / d

                limb.x += dx * error
                limb.y += dy * error
            }
        }
    }

    if (FlightState = 0 && !PanelOn)
        StepBehaviour(mouseVx, mouseVy)

    PrevMouseX := mx
    PrevMouseY := my

    if (PanelOn)
        StepPanel()

    if (PanelOn) {
        if (PanelDirty) {
            RenderBlob()
            PanelDirty := false
        }
    }
    else if (FlightState != 2)
        RenderCreature()
}


; ==============================================================================
; DIALOGUE PANEL CONTROL
; ==============================================================================

ToggleDialoguePanel() {
    global PanelOn, PanelTarget

    if (PanelOn && PanelTarget = 1)
        StartSpeechClose()
    else if (!PanelOn)
        StartSpeechOpen()
}

StartSpeechOpen() {
    global PanelOn, PanelTarget, PanelM, PanelM2, PanelV, PanelV2
    global PanelSettled, PanelDirty, FlightState, IsGrabbed, Beh

    if (FlightState != 0 || PanelOn)
        return

    Beh.clockUntil := 0
    IsGrabbed := false

    ResetBehaviours()

    PanelOn := true
    PanelTarget := 1
    PanelM := 0.0
    PanelM2 := 0.0
    PanelV := 0.03          ; small kick so it bulges out of the body
    PanelV2 := 0.015
    PanelSettled := false
    PanelDirty := true

    StartPanelInput()
}

StartSpeechClose() {
    global PanelOn, PanelTarget, PanelV, PanelV2, PanelSettled

    if (!PanelOn || PanelTarget = 0)
        return

    PanelTarget := 0
    PanelSettled := false
    PanelV -= 0.02
    PanelV2 -= 0.01

    StopPanelInput()
}

ForcePanelClosed() {
    global PanelOn, PanelTarget, PanelM, PanelM2, PanelV, PanelV2, PanelSettled

    StopPanelInput()

    PanelOn := false
    PanelTarget := 0
    PanelM := 0.0
    PanelM2 := 0.0
    PanelV := 0.0
    PanelV2 := 0.0
    PanelSettled := false
}

StartPanelInput() {
    global ih

    StopPanelInput()

    ih := InputHook("")
    ih.OnChar := OnPanelChar
    ih.OnKeyDown := OnPanelKey
    ih.KeyOpt("{Esc}", "S")
    ih.KeyOpt("{Backspace}{PgUp}{PgDn}{Up}{Down}", "NS")
    ih.Start()
}

StopPanelInput() {
    global ih

    if (IsObject(ih))
        ih.Stop()

    ih := ""
}

OnPanelChar(hook, ch) {
    global TypedText, PanelDirty

    code := Ord(ch)

    if (code < 32 || code = 127)
        return

    if (StrLen(TypedText) < 500) {
        TypedText .= ch
        PanelDirty := true
    }
}

OnPanelKey(hook, vk, sc) {
    global TypedText, PanelDirty, PanelRows, PanelPad

    if (vk = 8) {
        TypedText := SubStr(TypedText, 1, -1)
        PanelDirty := true
    }
    else if (vk = 33)
        ScrollPanel(PanelRows - PanelPad - 14)
    else if (vk = 34)
        ScrollPanel(-(PanelRows - PanelPad - 14))
    else if (vk = 38)
        ScrollPanel(1)
    else if (vk = 40)
        ScrollPanel(-1)
}

PasteIntoPanel() {
    global TypedText, PanelDirty

    clip := RegExReplace(A_Clipboard, "[\r\n\t]+", " ")
    TypedText := SubStr(TypedText . clip, 1, 500)
    PanelDirty := true
}

BeginDialogueSelection() {
    global mx, my, SelectionActive, SelectionDragging, SelectionPending
    global SelectionAnchorLine, SelectionAnchorCol
    global SelectionEndLine, SelectionEndCol, PanelDirty

    ; Any new press drops the previous selection (like a normal text field).
    if (SelectionActive) {
        SelectionActive := false
        PanelDirty := true
    }

    SelectionDragging := false
    SelectionPending := false

    if (!GetDialogueTextPosition(mx, my, &line, &col))
        return

    ; Don't select anything yet: a plain click stays a click. The selection
    ; only starts once the mouse is dragged onto a different character.
    SelectionPending := true
    SelectionDragging := true
    SelectionAnchorLine := line
    SelectionAnchorCol := col
    SelectionEndLine := line
    SelectionEndCol := col
}

UpdateDialogueSelection() {
    global mx, my, SelectionEndLine, SelectionEndCol, PanelDirty
    global SelectionActive, SelectionPending
    global SelectionAnchorLine, SelectionAnchorCol

    if (GetDialogueTextPosition(mx, my, &line, &col)) {

        if (SelectionPending) {
            if (line = SelectionAnchorLine && col = SelectionAnchorCol)
                return          ; still on the pressed character: just a click so far

            SelectionPending := false
            SelectionActive := true
            SelectionEndLine := line
            SelectionEndCol := col
            PanelDirty := true
            return
        }

        if (line != SelectionEndLine || col != SelectionEndCol) {
            SelectionEndLine := line
            SelectionEndCol := col
            PanelDirty := true
        }
    }
}

GetDialogueTextPosition(x, y, &line, &col) {
    global WorkLeft, WorkTop, CharW, CharH
    global PanelCol0, PanelRow0, PanelRows, PanelPad
    global HistLines, ScrollOff

    c := Floor((x - WorkLeft) / CharW) + 1
    r := Floor((y - WorkTop) / CharH) + 1
    pc := c - PanelCol0 + 1
    pr := r - PanelRow0 + 1

    nr := PanelRows - PanelPad
    historyRows := nr - 12

    ; History occupies panel rows 4 through (nr - 9).
    if (pr < 4 || pr > 3 + historyRows)
        return false

    total := HistLines.Length
    startIdx := Max(0, total - historyRows - ScrollOff)
    line := startIdx + pr - 3

    if (line < 1 || line > total)
        return false

    col := Clamp(pc - 3, 1, Max(1, StrLen(HistLines[line][2])))
    return true
}

CopySelectedDialogue() {
    global SelectionActive, SelectionAnchorLine, SelectionAnchorCol
    global SelectionEndLine, SelectionEndCol, HistLines

    if (!SelectionActive)
        return

    aLine := SelectionAnchorLine
    aCol := SelectionAnchorCol
    bLine := SelectionEndLine
    bCol := SelectionEndCol

    aPos := (aLine - 1) * 100000 + aCol
    bPos := (bLine - 1) * 100000 + bCol

    if (aPos > bPos) {
        tmp := aLine, aLine := bLine, bLine := tmp
        tmp := aCol, aCol := bCol, bCol := tmp
    }

    copied := ""
    Loop (bLine - aLine + 1) {
        lineNo := aLine + A_Index - 1
        lineText := HistLines[lineNo][2]
        fromCol := (lineNo = aLine) ? aCol : 1
        toCol := (lineNo = bLine) ? bCol : StrLen(lineText)

        if (toCol >= fromCol)
            copied .= SubStr(lineText, fromCol, toCol - fromCol + 1)

        if (lineNo < bLine)
            copied .= "`r`n"
    }

    A_Clipboard := copied
}

PanelWheelScroll(delta) {
    ; Mouse-wheel events can arrive in rapid bursts. Temporarily disable only
    ; the flood-warning interval while scrolling, then restore its prior value
    ; after 800 ms without another wheel event.
    global ScrollHotkeyOriginalInterval

    A_HotkeyInterval := 0
    SetTimer(RestoreScrollHotkeyFloodProtection, -800)
    ScrollPanel(delta)
}

RestoreScrollHotkeyFloodProtection() {
    global ScrollHotkeyOriginalInterval
    A_HotkeyInterval := ScrollHotkeyOriginalInterval
}

ScrollPanel(delta) {
    global ScrollOff, HistLines, PanelRows, PanelPad, PanelDirty

    maxOff := Max(0, HistLines.Length - (PanelRows - PanelPad - 12))
    ScrollOff := Clamp(ScrollOff + delta, 0, maxOff)
    PanelDirty := true
}

MouseOverPanel() {
    global PanelFinalCx, PanelFinalCy, PanelCols, PanelRows, CharW, CharH

    CoordMode("Mouse", "Screen")
    MouseGetPos(&x, &y)

    return Abs(x - PanelFinalCx) <= PanelCols * CharW / 2
        && Abs(y - PanelFinalCy) <= PanelRows * CharH / 2
}


; ==============================================================================
; SPRING (jelly) STEP - called once per frame while the panel is active
; ==============================================================================

StepPanel() {
    global PanelOn, PanelTarget, PanelM, PanelM2, PanelV, PanelV2
    global PanelSettled, PanelDirty, PanelLastCursor, PanelPrevL
    global SelectionDragging, SelectionPending

    ; Width spring: underdamped -> overshoots and wobbles.
    PanelV += (PanelTarget - PanelM) * 0.04
    PanelV *= 0.76
    PanelM += PanelV

    ; Height spring: softer and slower, so the blob squashes & stretches.
    PanelV2 += (PanelTarget - PanelM2) * 0.03
    PanelV2 *= 0.80
    PanelM2 += PanelV2

    if (PanelTarget = 0 && PanelM < 0.01 && PanelM2 < 0.01) {
        PanelOn := false
        PanelM := 0.0
        PanelM2 := 0.0
        PanelV := 0.0
        PanelV2 := 0.0
        PanelSettled := false
        return
    }

    wasSettled := PanelSettled

    PanelSettled := (
        PanelTarget = 1
        && Abs(PanelM - 1) < 0.012 && Abs(PanelV) < 0.004
        && Abs(PanelM2 - 1) < 0.012 && Abs(PanelV2) < 0.004
    )

    cur := Mod(A_TickCount // 500, 2)

    if (!PanelSettled || wasSettled != PanelSettled || cur != PanelLastCursor) {
        PanelDirty := true
        PanelLastCursor := cur
    }

    ; palette picker: react to a fresh left click (not a held button)
    lNow := GetKeyState("LButton", "P")

    if (lNow && !PanelPrevL && PanelSettled)
        HandlePanelClick()

    if (lNow && SelectionDragging && PanelSettled)
        UpdateDialogueSelection()

    if (!lNow && PanelPrevL) {
        SelectionDragging := false
        SelectionPending := false       ; released without dragging = plain click, nothing selected
    }

    PanelPrevL := lNow
}

HandlePanelClick() {
    global mx, my, WorkLeft, WorkTop, CharW, CharH
    global PanelCol0, PanelRow0, PanelCols, PalIdx, PanelDirty, ClearConfirm

    c := Floor((mx - WorkLeft) / CharW) + 1
    r := Floor((my - WorkTop) / CharH) + 1

    ; Header controls are drawn as part of the panel, not a separate window.
    tc := PanelCols - 6
    headerStartCol := PanelCol0 + 3
    if (r = PanelRow0 + 1) {
        if (ClearConfirm) {
            controls := "[YES] [NO]"
            yesStartCol := headerStartCol + tc - StrLen(controls)
            noStartCol := yesStartCol + 6
            if (c >= yesStartCol && c < yesStartCol + 5) {
                ClearDialogueChat(true)
                return
            }
            if (c >= noStartCol && c < noStartCol + 4) {
                ClearConfirm := false
                PanelDirty := true
                return
            }
        } else {
            clearLabel := (tc >= 20) ? "[CLEAR]" : "CLR"
            clearStartCol := headerStartCol + tc - StrLen(clearLabel)
            if (c >= clearStartCol && c < clearStartCol + StrLen(clearLabel)) {
                ClearDialogueChat()
                return
            }
        }
    }

    k := SwatchAt(c - PanelCol0 + 1, r - PanelRow0 + 1, true)

    if (k && k != PalIdx) {
        ApplyPalette(k)
        PanelDirty := true
        return
    }

    ; Start a text selection when the click lands in the visible history.
    BeginDialogueSelection()
}

; Which swatch (if any) occupies this panel text cell? Each palette is an outlined
; box one row tall; the selected one is drawn in full colour, the rest muted.
SwatchAt(pc, pr, forClick := false) {
    global Palettes, PalIdx, PanelRows, SwatchW, SwatchGap, SwatchC0, SwatchRaise

    if (pc < SwatchC0)
        return 0

    rel := pc - SwatchC0
    step := SwatchW + SwatchGap
    k := rel // step + 1

    if (k > Palettes.Length || Mod(rel, step) >= SwatchW)
        return 0

    ; every palette is a 1-row outlined box near the bottom of the panel
    if (pr = PanelRows - 2 - SwatchRaise)
        return k

    return 0
}

; Is this panel cell inside the dark rectangle behind the palette boxes?
InSwatchBackdrop(pc, pr) {
    global PanelRows, SwatchW, SwatchGap, SwatchC0, SwatchTotal, SwatchRaise

    return (pc >= SwatchC0 - 1 && pc <= SwatchC0 + SwatchTotal
        && pr >= PanelRows - 3 - SwatchRaise && pr <= PanelRows - 1 - SwatchRaise)
}

BackdropGlyph() {
    global SwatchGlyphs, Palettes, PalIdx, hPanelFont, CellW, CellH

    key := "backdrop|" PalIdx

    if (SwatchGlyphs.Has(key))
        return SwatchGlyphs[key]

    g := CreateGlyphBitmap(" ", 0x00FFFFFF, 255, hPanelFont, CellW, CellH, DimCol(Palettes[PalIdx].bg, 0.35), 255)
    SwatchGlyphs[key] := g

    return g
}

; Scale a COLORREF's brightness (f < 1 = darker / more muted).
DimCol(ref, f) {
    r := Round((ref & 0xFF) * f)
    g := Round(((ref >> 8) & 0xFF) * f)
    b := Round(((ref >> 16) & 0xFF) * f)
    return (b << 16) | (g << 8) | r
}

; Glyph for one cell of a palette box (pc/pr = panel column/row). Drawn as plain
; pixels (no text): solid fill, with a 2px outline along the box's outer edge.
; Selected box = full palette colour + bright outline; others = dark and muted.
SwatchGlyph(k, pc, pr) {
    global SwatchGlyphs, Palettes, PalIdx, CellW, CellH, hDC
    global PanelRows, SwatchW, SwatchGap, SwatchC0, SwatchRaise

    sel := (k = PalIdx)
    cx := Mod(pc - SwatchC0, SwatchW + SwatchGap)

    left := (cx = 0)
    right := (cx = SwatchW - 1)
    top := (pr = PanelRows - 2 - SwatchRaise)       ; single-row box: its one row is both
    bottom := top                                   ; the top and the bottom edge

    key := k "|" (sel ? 1 : 0) "|" (left ? 1 : 0) (right ? 1 : 0) (top ? 1 : 0) (bottom ? 1 : 0)

    if (SwatchGlyphs.Has(key))
        return SwatchGlyphs[key]

    P := Palettes[k]

    fillCol := sel ? P.sw : DimCol(P.sw, 0.30)
    lineCol := sel ? P.hi : DimCol(P.sw, 0.60)

    gDC := DllCall("CreateCompatibleDC", "Ptr", hDC, "Ptr")
    gBI := CreateDIBHeader(CellW, CellH)
    gBits := 0
    gBM := DllCall("CreateDIBSection", "Ptr", gDC, "Ptr", gBI, "UInt", 0,
        "Ptr*", &gBits, "Ptr", 0, "UInt", 0, "Ptr")
    oldBM := DllCall("SelectObject", "Ptr", gDC, "Ptr", gBM, "Ptr")

    ; COLORREF (BGR) -> opaque 0xAARRGGBB
    fillPx := 0xFF000000 | ((fillCol & 0xFF) << 16) | (fillCol & 0xFF00) | ((fillCol >> 16) & 0xFF)
    linePx := 0xFF000000 | ((lineCol & 0xFF) << 16) | (lineCol & 0xFF00) | ((lineCol >> 16) & 0xFF)

    t := 2          ; outline thickness in pixels
    y := 0
    while (y < CellH) {
        x := 0
        while (x < CellW) {
            edge := (left && x < t) || (right && x >= CellW - t)
                 || (top && y < t) || (bottom && y >= CellH - t)
            NumPut("UInt", edge ? linePx : fillPx, gBits, (y * CellW + x) * 4)
            x++
        }
        y++
    }

    g := {dc: gDC, bm: gBM, oldBM: oldBM, oldFn: 0}
    SwatchGlyphs[key] := g

    return g
}


; ==============================================================================
; BLOB RENDERER (same glyphs / lighting as the creature, deformable shape)
; ==============================================================================

RenderBlob() {

    global CenterX, CenterY, TickCount, mx, my, Limbs
    global WorkLeft, WorkTop, WorkRight, WorkBottom
    global CharW, CharH, CellW, CellH, GridCols, GridRows
    global BodyRadius, LightX, LightY, LightZ, RimStrength
    global LightFlickerStrength, LightNoiseStrength
    global BackRimStrength, GlintOn, LightGlintPos, EyeGlintOn, EyeGlintGlyph
    global Glyphs, EyeWhiteGlyph, PupilGlyph, LimbGlyphs
    global FrameDC, FrameBits, MaxBufW, MaxBufH
    global Hwnd, hDC, ptDst, ptSrc, szWin, blend
    global PanelM, PanelM2, PanelV, PanelSettled
    global PanelCols, PanelRows, PanelCol0, PanelRow0
    global PanelFinalCx, PanelFinalCy

    m := Clamp(PanelM, 0.0, 1.0)
    fx := Clamp(PanelM, 0.0, 1.07)
    fy := Clamp(PanelM2, 0.0, 1.07)

    finalHw := PanelCols * CharW / 2
    finalHh := PanelRows * CharH / 2

    cx := CenterX + (PanelFinalCx - CenterX) * fx
    cy := CenterY + (PanelFinalCy - CenterY) * fy
    hw := BodyRadius + (finalHw - BodyRadius) * fx
    hh := BodyRadius + (finalHh - BodyRadius) * fy

    n := 2.0 + 6.0 * m                     ; circle -> rounded rectangle
    mb := m * m                            ; sphere shading -> tube shading
    amp := 0.07 * Min(1.0, Abs(PanelV) * 9.0) + 0.05 * Sin(m * 3.14159)

    Tpx := Min(2 * CharW, 1.4 * CharH)     ; border thickness
    textMix := Clamp((m - 0.55) / 0.35, 0.0, 1.0)
    eyeS := Max(0.0, 1.0 - m * 4.0)
    settled := PanelSettled

    rowsData := settled ? BuildPanelRows() : ""

    UpdateCursorLight(cx, cy)

    mouseAngle := ATan2(my - cy, mx - cx)
    pupilX := cx + Cos(mouseAngle) * 8 * eyeS
    pupilY := cy + Sin(mouseAngle) * 8 * eyeS

    minX := cx - hw - 40
    maxX := cx + hw + 40
    minY := cy - hh - 40
    maxY := cy + hh + 40

    colStart := Clamp(Floor((minX - WorkLeft) / CharW), 1, GridCols)
    colEnd   := Clamp(Ceil((maxX - WorkLeft) / CharW), 1, GridCols)
    rowStart := Clamp(Floor((minY - WorkTop) / CharH), 1, GridRows)
    rowEnd   := Clamp(Ceil((maxY - WorkTop) / CharH), 1, GridRows)

    winX := WorkLeft + Round((colStart - 1) * CharW)
    winY := WorkTop + Round((rowStart - 1) * CharH)

    winW := Clamp(Min(Ceil((colEnd - colStart + 1) * CharW) + 32, WorkRight - winX), 32, MaxBufW)
    winH := Clamp(Min(Ceil((rowEnd - rowStart + 1) * CharH) + 32, WorkBottom - winY), 32, MaxBufH)

    DllCall("RtlZeroMemory", "Ptr", FrameBits, "UPtr", MaxBufW * MaxBufH * 4)

    ; ---- limbs retract into the body as it swells ----
    lf := Max(0.0, 1.0 - m * 8.0)

    if (lf > 0) {
        for limb in Limbs {

            attachX := CenterX + limb.cfg.offsetX + (cx - CenterX)
            attachY := CenterY + limb.cfg.offsetY + (cy - CenterY)

            Loop 3 {

                t := A_Index / 3.0

                currX := attachX + (limb.x - (CenterX + limb.cfg.offsetX)) * t * lf
                currY := attachY + (limb.y - (CenterY + limb.cfg.offsetY)) * t * lf

                lLocalX := Round(currX) - winX
                lLocalY := Round(currY) - winY

                if (lLocalX >= 0 && lLocalX <= winW - CharW
                    && lLocalY >= 0 && lLocalY <= winH - CharH) {

                    DllCall("BitBlt", "Ptr", FrameDC, "Int", lLocalX, "Int", lLocalY,
                        "Int", CellW, "Int", CellH, "Ptr", LimbGlyphs[A_Index].dc,
                        "Int", 0, "Int", 0, "UInt", 0x00CC0020)
                }
            }
        }
    }

    ; ---- body / panel ----
    r := rowStart

    while (r <= rowEnd) {

        py := WorkTop + (r - 0.5) * CharH
        localY := WorkTop + Round((r - 1) * CharH) - winY
        dyp := py - cy

        c := colStart

        while (c <= colEnd) {

            px := WorkLeft + (c - 0.5) * CharW
            dxp := px - cx

            ; domain warp = wobble
            dx := dxp / hw + amp * Sin(py * 0.035 + TickCount * 0.22)
            dy := dyp / hh + amp * Sin(px * 0.035 + TickCount * 0.19)

            d := Abs(dx) ** n + Abs(dy) ** n

            if (d <= 1.0) {

                localX := WorkLeft + Round((c - 1) * CharW) - winX
                gDC := 0

                if (eyeS > 0 && Hypot(px - pupilX, py - pupilY) < 8 * eyeS)
                    gDC := PupilGlyph.dc

                else if (eyeS > 0 && Hypot(dxp, dyp) < 22 * eyeS)
                    gDC := EyeWhiteGlyph.dc

                else {

                    ex := hw - Abs(dxp)
                    ey := hh - Abs(dyp)

                    if (textMix > 0
                        && Min(ex, ey) >= Tpx
                        && Mod(c * 7 + r * 13 + Mod(c * r, 11), 16) / 16.0 < textMix) {

                        ; interior of the panel: dark ASCII text surface
                        ch := " "
                        kind := 3
                        swIdx := 0
                        inBd := false
                        dialogueCell := false

                        if (settled) {

                            pc := c - PanelCol0 + 1
                            pr := r - PanelRow0 + 1

                            if (pc >= 4 && pc <= PanelCols - 3 && pr >= 1 && pr <= PanelRows) {

                                dialogueCell := true
                                row := rowsData[pr]
                                ch := SubStr(row[2], pc - 3, 1)
                                kind := row[1]

                                if ((ch = "" || ch = " ") && kind != 6) {
                                    ch := " "
                                    kind := 3
                                }

                                swIdx := SwatchAt(pc, pr)
                                inBd := InSwatchBackdrop(pc, pr)
                            }
                        }

                        if (kind = 6) {
                            gDC := GetRuleGlyph().dc
                        } else {
                            gDC := swIdx ? SwatchGlyph(swIdx, pc, pr).dc
                                 : inBd ? BackdropGlyph().dc
                                 : (dialogueCell && IsDialogueCellSelected(pr, pc)) ? GetSelectedTextGlyph(ch).dc
                                 : GetTextGlyph(ch, kind).dc
                        }
                    }

                    else {

                        nxS := Clamp(dx, -1.0, 1.0)
                        nyS := Clamp(dy, -1.0, 1.0)

                        if (ex < ey) {
                            u := Clamp(1.0 - ex / Tpx, 0.0, 1.0)
                            nxT := (dxp > 0) ? u : -u
                            nyT := 0.0
                        } else {
                            u := Clamp(1.0 - ey / Tpx, 0.0, 1.0)
                            nxT := 0.0
                            nyT := (dyp > 0) ? u : -u
                        }

                        nx := nxS * (1 - mb) + nxT * mb
                        ny := nyS * (1 - mb) + nyT * mb
                        nz := Sqrt(Max(0.0, 1.0 - nx * nx - ny * ny))

                        dirLight := nx * LightX + ny * LightY + nz * LightZ
                        rimLight := ((1.0 - nz) ** 2.8) * RimStrength
                        flicker := LightFlicker(A_TickCount)
                        grain := CellNoise(c, r, Floor(A_TickCount / 85))
                        shade := dirLight + rimLight + BackRim(nx, ny, nz) + GlintBoost(nx, ny, dirLight)
                            + flicker * LightFlickerStrength
                            + (grain - 0.5) * LightNoiseStrength

                        gIdx := (shade >= 0.68) ? 1
                              : (shade >= 0.40) ? 2
                              : (shade >= 0.14) ? 3
                              : (shade >= -0.10) ? 4
                              : 5

                        gDC := Glyphs[gIdx].dc
                    }
                }

                DllCall("BitBlt", "Ptr", FrameDC, "Int", localX, "Int", localY,
                    "Int", CellW, "Int", CellH, "Ptr", gDC,
                    "Int", 0, "Int", 0, "UInt", 0x00CC0020)
            }

            c++
        }

        r++
    }

    NumPut("Int", winX, ptDst, 0)
    NumPut("Int", winY, ptDst, 4)
    NumPut("Int", winW, szWin, 0)
    NumPut("Int", winH, szWin, 4)

    DllCall("UpdateLayeredWindow", "Ptr", Hwnd, "Ptr", hDC, "Ptr", ptDst,
        "Ptr", szWin, "Ptr", FrameDC, "Ptr", ptSrc, "UInt", 0,
        "Ptr", blend, "UInt", 2)
}


; ==============================================================================
; PANEL TEXT LAYOUT
; ==============================================================================

GetTextGlyph(ch, kind) {

    global TextGlyphs, TextKindCols, hPanelFont, CellW, CellH, PanelBg

    key := ch "|" kind

    if (TextGlyphs.Has(key))
        return TextGlyphs[key]

    g := CreateGlyphBitmap(
        ch,
        TextKindCols[kind],
        255,
        hPanelFont,
        CellW,
        CellH,
        PanelBg,
        255
    )

    TextGlyphs[key] := g
    return g
}

; A continuous horizontal rule made from pixels, not font characters.
; Adjacent cells overlap slightly, so the line has no hyphen-like gaps.
GetRuleGlyph() {
    global RuleGlyphs, TextKindCols, CellW, CellH, hDC, PanelBg

    lineCol := TextKindCols[3]
    cacheKey := lineCol "|" PanelBg
    if (RuleGlyphs.Has(cacheKey))
        return RuleGlyphs[cacheKey]

    gDC := DllCall("CreateCompatibleDC", "Ptr", hDC, "Ptr")
    gBI := CreateDIBHeader(CellW, CellH)
    gBits := 0
    gBM := DllCall("CreateDIBSection", "Ptr", gDC, "Ptr", gBI, "UInt", 0,
        "Ptr*", &gBits, "Ptr", 0, "UInt", 0, "Ptr")
    oldBM := DllCall("SelectObject", "Ptr", gDC, "Ptr", gBM, "Ptr")

    ; Fill the entire cell with opaque panel colour before drawing the rule.
    ; COLORREF (0x00BBGGRR) -> opaque DIB pixel (0xAARRGGBB).
    bgPx := 0xFF000000 | ((PanelBg & 0xFF) << 16) | (PanelBg & 0xFF00) | ((PanelBg >> 16) & 0xFF)
    linePx := 0xFF000000 | ((lineCol & 0xFF) << 16) | (lineCol & 0xFF00) | ((lineCol >> 16) & 0xFF)

    Loop CellH {
        y := A_Index - 1
        Loop CellW
            NumPut("UInt", bgPx, gBits, (y * CellW + A_Index - 1) * 4)
    }

    ; A subtle one-pixel rule over the opaque background.
    lineY := Floor(CellH / 2)
    Loop CellW
        NumPut("UInt", linePx, gBits, (lineY * CellW + A_Index - 1) * 4)

    glyph := {dc: gDC, bm: gBM, oldBM: oldBM, oldFn: 0}
    RuleGlyphs[cacheKey] := glyph
    return glyph
}

IsDialogueCellSelected(pr, pc) {
    global SelectionActive, SelectionAnchorLine, SelectionAnchorCol
    global SelectionEndLine, SelectionEndCol
    global HistLines, PanelRows, PanelPad, ScrollOff

    if (!SelectionActive)
        return false

    nr := PanelRows - PanelPad
    historyRows := nr - 12
    total := HistLines.Length
    startIdx := Max(0, total - historyRows - ScrollOff)
    lineNo := startIdx + pr - 3
    charNo := pc - 3

    aLine := SelectionAnchorLine, aCol := SelectionAnchorCol
    bLine := SelectionEndLine, bCol := SelectionEndCol
    if ((aLine - 1) * 100000 + aCol > (bLine - 1) * 100000 + bCol) {
        t := aLine, aLine := bLine, bLine := t
        t := aCol, aCol := bCol, bCol := t
    }

    return (lineNo > aLine || (lineNo = aLine && charNo >= aCol))
        && (lineNo < bLine || (lineNo = bLine && charNo <= bCol))
}

GetSelectedTextGlyph(ch) {
    global SelectedTextGlyphs, hPanelFont, CellW, CellH

    if (SelectedTextGlyphs.Has(ch))
        return SelectedTextGlyphs[ch]

    g := CreateGlyphBitmap(
        ch,
        0x00FFFFFF,
        255,
        hPanelFont,
        CellW,
        CellH,
        0x00604020,
        255
    )
    SelectedTextGlyphs[ch] := g
    return g
}

BuildPanelRows() {

    global PanelRows, PanelPad, PanelCols, HistLines, ScrollOff
    global TypedText, Thinking, ClearConfirm

    nr := PanelRows - PanelPad   ; rows the layout is anchored to (extra pad stays blank)

    tc := PanelCols - 6          ; text columns (panel cols 4 .. PanelCols-3)

    rows := []

    Loop PanelRows
        rows.Push([3, ""])

    titleText := (ClearConfirm)
        ? "CLEAR CHAT?"
        : ((tc >= 32) ? "[ OBSERVER // DIALOGUE ]" : (tc >= 16 ? "[ OBSERVER ]" : "OBS"))
    if (Thinking && !ClearConfirm)
        titleText .= "  ..."

    headerControls := ClearConfirm ? "[YES] [NO]" : ((tc >= 20) ? "[CLEAR]" : "CLR")
    clearGap := Max(1, tc - StrLen(titleText) - StrLen(headerControls))
    headerText := titleText RepeatText(" ", clearGap) headerControls
    rows[2] := [4, headerText]
    rows[3] := [6, ""]

    hr := nr - 12
    total := HistLines.Length
    startIdx := Max(0, total - hr - ScrollOff)

    Loop hr {

        idx := startIdx + A_Index

        if (idx >= 1 && idx <= total)
            rows[3 + A_Index] := HistLines[idx]
    }

    rows[nr - 8] := [6, ""]

    shown := TypedText

    if (StrLen(shown) > tc - 4)
        shown := SubStr(shown, -(tc - 5))

    cursor := (Mod(A_TickCount // 500, 2) = 0) ? "█" : " "

    rows[nr - 7] := [5, "> " shown cursor]

    return rows
}

SanitizeText(s) {

    ; Preserve real paragraph breaks from the Python backend.
    ; Normalize Windows and legacy line endings to a single LF.
    s := StrReplace(s, "`r`n", "`n")
    s := StrReplace(s, "`r", "`n")
    s := StrReplace(s, "`t", " ")

    s := StrReplace(s, "“", '"')
    s := StrReplace(s, "”", '"')
    s := StrReplace(s, "‘", "'")
    s := StrReplace(s, "’", "'")
    s := StrReplace(s, "—", "-")
    s := StrReplace(s, "–", "-")
    s := StrReplace(s, "…", "...")

    return s
}

WrapDialogueText(text, width) {

    width := Max(8, width)

    lines := []
    paragraphs := StrSplit(text, "`n")

    ; Keep intentional blank lines, but wrap each paragraph to the
    ; current dialogue-panel width. No fixed character width is assumed.
    for paragraph in paragraphs {

        paragraph := Trim(paragraph, " `t")

        if (paragraph = "") {
            lines.Push("")
            continue
        }

        words := StrSplit(paragraph, " ")
        currentLine := ""

        for word in words {

            if (word = "")
                continue

            while (StrLen(word) > width) {

                if (currentLine != "") {
                    lines.Push(currentLine)
                    currentLine := ""
                }

                lines.Push(SubStr(word, 1, width))
                word := SubStr(word, width + 1)
            }

            if (word = "")
                continue

            if (currentLine = "")
                currentLine := word

            else if (StrLen(currentLine) + 1 + StrLen(word) <= width)
                currentLine .= " " word

            else {
                lines.Push(currentLine)
                currentLine := word
            }
        }

        if (currentLine != "")
            lines.Push(currentLine)
    }

    if (lines.Length = 0)
        lines.Push("")

    return lines
}

RepeatText(character, count) {

    output := ""

    Loop Max(0, count)
        output .= character

    return output
}

RebuildHistLines() {

    global Msgs, HistLines, PanelCols

    tc := PanelCols - 6
    HistLines := []

    for msg in Msgs {

        if (msg.role = "user") {
            prefix := "YOU> "
            pad := "     "
            kind := 2
        } else {
            prefix := "(o) "
            pad := "    "
            kind := 1
        }

        ; Tokens are interpreted only for the startup briefing message.
        ; All ordinary conversation is rendered literally as plain text.
        if (msg.HasOwnProp("briefingFormat") && msg.briefingFormat) {
            paragraphs := StrSplit(msg.text, "`n")

            for i, paragraph in paragraphs {
                line := Trim(paragraph, " `t")

                if (line = "[[OBSERVER_BRIEFING_RULE_V1]]") {
                    HistLines.Push([6, ""])
                    continue
                }

                wrapped := WrapDialogueText(paragraph, tc - StrLen(prefix))
                for j, ln in wrapped
                    HistLines.Push([kind, (i = 1 && j = 1 ? prefix : pad) ln])
            }
        } else {
            wrapped := WrapDialogueText(msg.text, tc - StrLen(prefix))
            for i, ln in wrapped
                HistLines.Push([kind, (i = 1 ? prefix : pad) ln])
        }

        HistLines.Push([3, ""])
    }
}


; MESSAGES
; ==============================================================================

AppendDialogueMessage(role, message, briefingFormat := false) {

    global Msgs, ScrollOff, PanelDirty, SelectionActive, SelectionDragging, SelectionPending
    global PanelRows, PanelPad
    SelectionActive := false
    SelectionDragging := false
    SelectionPending := false

    Msgs.Push({role: role, text: SanitizeText(message), briefingFormat: briefingFormat})

    RebuildHistLines()

    if (briefingFormat)
        ScrollOff := Max(0, HistLines.Length - (PanelRows - PanelPad - 12))
    else
        ScrollOff := 0

    PanelDirty := true
}

ClearDialogueChat(confirm := false) {
    global Msgs, HistLines, ScrollOff, PanelDirty
    global SelectionActive, SelectionDragging, SelectionPending, ClearConfirm

    ; First click switches the header into an inline [YES] [NO] prompt.
    ; Only an explicit click on [YES] clears the messages.
    if (!confirm) {
        ClearConfirm := true
        PanelDirty := true
        return
    }

    ClearConfirm := false
    Msgs := []
    HistLines := []
    ScrollOff := 0
    SelectionActive := false
    SelectionDragging := false
    SelectionPending := false
    PanelDirty := true
}

SendDialogue(*) {

    global TypedText, Thinking, PanelDirty, PanelOn

    userText := Trim(TypedText)

    if (userText = "" || Thinking)
        return

    TypedText := ""

    AppendDialogueMessage("user", userText)

    Thinking := true

    if (PanelOn)
        RenderBlob()               ; show "..." immediately

    if !StartCreatureRequest(userText, "chat") {
        Thinking := false
        if (PanelOn)
            RenderBlob()
    }
}

ShowSpeechBubble(replyText, briefingFormat := false) {

    global PanelOn

    AppendDialogueMessage("observer", replyText, briefingFormat)

    if (!PanelOn)
        StartSpeechOpen()
}

StartTyping() {
    ToggleDialoguePanel()
}

; ==============================================================================
; CLOCK (drawn by the creature itself, in his font and palette - see DrawClockCard)
; ==============================================================================

ShowClock() {

    global Beh, FlightState

    if (FlightState != 0)
        return

    Beh.clockStart := A_TickCount
    Beh.clockUntil := Beh.clockStart + 3500
}


; ==============================================================================
; HOME BUTTON HOLD DETECTION
; ==============================================================================

HandleHomeButton() {

    global HomeHoldStart, HomeHandled
    global HomeHoldDuration, FlightState

    if (GetKeyState("Home", "P")) {

        if (!HomeHoldStart)
            HomeHoldStart := A_TickCount

        if (
            !HomeHandled
            && A_TickCount - HomeHoldStart >= HomeHoldDuration
        ) {

            HomeHandled := true

            if (FlightState = 0)
                MinimizeCreature()

            else if (FlightState = 2 || FlightState = 1)
                RestoreCreature()
        }

    } else {

        HomeHoldStart := 0
        HomeHandled := false
    }
}


; ==============================================================================
; MINIMISATION & RESTORATION
; ==============================================================================

MinimizeCreature() {

    global FlightState
    global CenterX, CenterY
    global SavedX, SavedY
    global IsGrabbed
    global Beh

    Beh.clockUntil := 0

    if (FlightState != 0)
        return

    ForcePanelClosed()
    ResetBehaviours()

    SavedX := CenterX
    SavedY := CenterY

    IsGrabbed := false

    FlightState := 1
}

RestoreCreature() {

    global FlightState
    global CenterX, CenterY
    global SavedX, SavedY
    global TargetBarX, TargetBarY
    global PetGui, SidebarGui

    if (FlightState = 0)
        return

    CenterX := TargetBarX
    CenterY := TargetBarY

    PetGui.Show("NA")

    FlightState := 3
}


; ==============================================================================
; RENDER SIDEBAR
; ==============================================================================

RenderSidebar() {

    global SidebarDC, SidebarBits, SidebarHwnd, hDC
    global SidebarGlyphs, SidebarAnimProgress
    global WorkRight, WorkTop

    global CharW, CharH, CellW, CellH

    winW := 20
    winH := 220

    DllCall(
        "RtlZeroMemory",
        "Ptr", SidebarBits,
        "UPtr", 40 * 220 * 4
    )

    rows := 9
    cols := 2

    Loop rows {

        r := A_Index

        localY := (r - 1) * CharH

        factor :=
            Sin((r / rows) * 3.14159)
            * SidebarAnimProgress

        gIdx := Clamp(
            Round(factor * (SidebarGlyphs.Length - 1)) + 1,
            1,
            SidebarGlyphs.Length
        )

        Loop cols {

            c := A_Index

            localX := (c - 1) * CharW

            DllCall(
                "BitBlt",
                "Ptr", SidebarDC,
                "Int", localX,
                "Int", localY,
                "Int", CellW,
                "Int", CellH,
                "Ptr", SidebarGlyphs[gIdx].dc,
                "Int", 0,
                "Int", 0,
                "UInt", 0x00CC0020
            )
        }
    }

    ptDst := Buffer(8, 0)
    ptSrc := Buffer(8, 0)
    szWin := Buffer(8, 0)
    blend := Buffer(4, 0)

    NumPut("Int", WorkRight - 16, ptDst, 0)
    NumPut("Int", WorkTop + 150, ptDst, 4)

    NumPut("Int", winW, szWin, 0)
    NumPut("Int", winH, szWin, 4)

    NumPut("UChar", 0, blend, 0)
    NumPut("UChar", 0, blend, 1)
    NumPut("UChar", 255, blend, 2)
    NumPut("UChar", 1, blend, 3)

    DllCall(
        "UpdateLayeredWindow",
        "Ptr", SidebarHwnd,
        "Ptr", hDC,
        "Ptr", ptDst,
        "Ptr", szWin,
        "Ptr", SidebarDC,
        "Ptr", ptSrc,
        "UInt", 0,
        "Ptr", blend,
        "UInt", 2
    )
}


; ==============================================================================
; RENDER ENGINE
; ==============================================================================

RenderCreature() {

    global CenterX, CenterY
    global VelX, VelY
    global TickCount, mx, my
    global Limbs

    global WorkLeft, WorkTop
    global WorkRight, WorkBottom

    global CharW, CharH
    global CellW, CellH

    global GridCols, GridRows

    global BodyRadius

    global LightX, LightY, LightZ
    global RimStrength
    global LightFlickerStrength, LightNoiseStrength
    global BackRimStrength, GlintOn, LightGlintPos, EyeGlintOn, EyeGlintGlyph

    global Glyphs, BackgroundGlyph
    global EyeWhiteGlyph, PupilGlyph
    global LimbGlyphs

    global FrameDC, FrameBits
    global MaxBufW, MaxBufH

    global Hwnd, hDC
    global ptDst, ptSrc, szWin, blend

    rX := BodyRadius * Max(1.0, Beh.sx)
    rY := BodyRadius * Max(1.0, Beh.sy)

    minX := CenterX - rX - 40 - Beh.pad
    maxX := CenterX + rX + 40 + Beh.pad

    minY := CenterY - rY - 40 - Beh.pad
    maxY := CenterY + rY + 40 + Beh.pad

    colStart := Clamp(
        Floor((minX - WorkLeft) / CharW),
        1,
        GridCols
    )

    colEnd := Clamp(
        Ceil((maxX - WorkLeft) / CharW),
        1,
        GridCols
    )

    rowStart := Clamp(
        Floor((minY - WorkTop) / CharH),
        1,
        GridRows
    )

    rowEnd := Clamp(
        Ceil((maxY - WorkTop) / CharH),
        1,
        GridRows
    )

    winX := WorkLeft + Round((colStart - 1) * CharW)
    winY := WorkTop + Round((rowStart - 1) * CharH)

    winW := Clamp(
        Min(
            Ceil((colEnd - colStart + 1) * CharW) + 32,
            WorkRight - winX
        ),
        32,
        MaxBufW
    )

    winH := Clamp(
        Min(
            Ceil((rowEnd - rowStart + 1) * CharH) + 32,
            WorkBottom - winY
        ),
        32,
        MaxBufH
    )

    DllCall(
        "RtlZeroMemory",
        "Ptr", FrameBits,
        "UPtr", MaxBufW * MaxBufH * 4
    )

    ; Lightning goes in first, so the umbrella, limbs and body are drawn over it
    if (A_TickCount < Beh.lightningUntil)
        DrawLightningBolt(winX, winY, winW, winH)

    DrawUmbrella(winX, winY, winW, winH)

    ; ======================================================================
    ; LIMBS
    ; ======================================================================

    for limb in Limbs {

        attachX := CenterX + limb.cfg.offsetX
        attachY := CenterY + limb.cfg.offsetY

        Loop 3 {

            t := A_Index / 3.0

            currX := attachX + (limb.x - attachX) * t
            currY := attachY + (limb.y - attachY) * t

            lLocalX := Round(currX) - winX
            lLocalY := Round(currY) - winY

            if (
                lLocalX >= 0
                && lLocalX <= winW - CharW
                && lLocalY >= 0
                && lLocalY <= winH - CharH
                && !InClip(currX, currY)
            ) {

                DllCall(
                    "BitBlt",
                    "Ptr", FrameDC,
                    "Int", lLocalX,
                    "Int", lLocalY,
                    "Int", CellW,
                    "Int", CellH,
                    "Ptr", LimbGlyphs[A_Index].dc,
                    "Int", 0,
                    "Int", 0,
                    "UInt", 0x00CC0020
                )
            }
        }
    }


    ; ======================================================================
    ; BODY
    ; ======================================================================

    eyeNormal := (Beh.eyeOpen >= 0.999 && Abs(Beh.eyeR - 22.0) < 0.01)
    eyeIsLine := (Beh.eyeOpen < 0.14)

    UpdateCursorLight(CenterX, CenterY)

    mouseAngle := ATan2(my - CenterY, mx - CenterX)
    pupilX := CenterX + Cos(mouseAngle) * Beh.pupilOff
    pupilY := CenterY + Sin(mouseAngle) * Beh.pupilOff * Max(Beh.eyeOpen, 0.0)

    r := rowStart

    while (r <= rowEnd) {

        py := WorkTop + (r - 0.5) * CharH

        localY :=
            WorkTop + Round((r - 1) * CharH) - winY

        ny := (py - CenterY) / (BodyRadius * Beh.sy)

        c := colStart

        while (c <= colEnd) {

            px := WorkLeft + (c - 0.5) * CharW

            nx := (px - CenterX) / (BodyRadius * Beh.sx)

            rSq := nx*nx + ny*ny

            if (rSq <= 1.0 && !InClip(px, py)) {

                nz := Sqrt(1.0 - rSq)

                eyeDx := px - CenterX
                eyeDy := py - CenterY

                isEyeWhite := false
                isPupil := false

                if (eyeNormal) {

                    ; his normal face, exactly as before

                    isEyeWhite := (Hypot(eyeDx, eyeDy) < 22)
                    isPupil := (Hypot(px - pupilX, py - pupilY) < Beh.pupilR)
                }

                else if (eyeIsLine) {

                    ; closed eye: a flat line (arched when he's happy)

                    lineY := -Beh.arc * 6.0 * (1.0 - Min(1.0, (eyeDx / Beh.eyeR) ** 2))

                    isPupil := (Abs(eyeDx) < Beh.eyeR && Abs(eyeDy - lineY) <= CharH * 0.5)
                }

                else {

                    ; half-open / wide eye

                    isEyeWhite := ((eyeDx / Beh.eyeR) ** 2 + (eyeDy / (Beh.eyeR * Beh.eyeOpen)) ** 2 < 1.0)
                    isPupil := isEyeWhite && (Hypot(px - pupilX, py - pupilY) < Beh.pupilR)
                }

                localX :=
                    WorkLeft + Round((c - 1) * CharW) - winX

                if (isPupil) {

                    DllCall(
                        "BitBlt",
                        "Ptr", FrameDC,
                        "Int", localX,
                        "Int", localY,
                        "Int", CellW,
                        "Int", CellH,
                        "Ptr", PupilGlyph.dc,
                        "Int", 0,
                        "Int", 0,
                        "UInt", 0x00CC0020
                    )
                }

                else if (isEyeWhite) {

                    DllCall(
                        "BitBlt",
                        "Ptr", FrameDC,
                        "Int", localX,
                        "Int", localY,
                        "Int", CellW,
                        "Int", CellH,
                        "Ptr", EyeWhiteGlyph.dc,
                        "Int", 0,
                        "Int", 0,
                        "UInt", 0x00CC0020
                    )
                }

                else {

                    dirLight :=
                        nx * LightX
                        + ny * LightY
                        + nz * LightZ

                    rimLight :=
                        ((1.0 - nz) ** 2.8) * RimStrength

                    flicker := LightFlicker(A_TickCount)
                    grain := CellNoise(c, r, Floor(A_TickCount / 85))
                    shade := dirLight + rimLight + BackRim(nx, ny, nz) + GlintBoost(nx, ny, dirLight)
                        + flicker * LightFlickerStrength
                        + (grain - 0.5) * LightNoiseStrength

                    gIdx := (shade >= 0.68) ? 1
                          : (shade >= 0.40) ? 2
                          : (shade >= 0.14) ? 3
                          : (shade >= -0.10) ? 4
                          : 5

                    drawGlyph := Glyphs[gIdx]

                    DllCall(
                        "BitBlt",
                        "Ptr", FrameDC,
                        "Int", localX,
                        "Int", localY,
                        "Int", CellW,
                        "Int", CellH,
                        "Ptr", drawGlyph.dc,
                        "Int", 0,
                        "Int", 0,
                        "UInt", 0x00CC0020
                    )
                }
            }

            c++
        }

        r++
    }


    ; ---- eye catch-light: a tiny white glint on the side of the pupil facing the cursor ----
    if (EyeGlintOn && eyeNormal && Beh.pupilR >= 5.0) {
        gx := pupilX + LightX * Beh.pupilR * 0.5 - 2
        gy := pupilY + LightY * Beh.pupilR * 0.5 - 2
        gLX := Round(gx) - winX
        gLY := Round(gy) - winY
        if (gLX >= 0 && gLX <= winW - 4 && gLY >= 0 && gLY <= winH - 4 && !InClip(gx + 2, gy + 2))
            DllCall("BitBlt", "Ptr", FrameDC, "Int", gLX, "Int", gLY, "Int", 4, "Int", 4, "Ptr", EyeGlintGlyph.dc, "Int", 0, "Int", 0, "UInt", 0x00CC0020)
    }

    DrawProps(winX, winY, winW, winH)

    ; ======================================================================
    ; DISPLAY FRAME
    ; ======================================================================

    NumPut("Int", winX, ptDst, 0)
    NumPut("Int", winY, ptDst, 4)

    NumPut("Int", winW, szWin, 0)
    NumPut("Int", winH, szWin, 4)

    DllCall(
        "UpdateLayeredWindow",
        "Ptr", Hwnd,
        "Ptr", hDC,
        "Ptr", ptDst,
        "Ptr", szWin,
        "Ptr", FrameDC,
        "Ptr", ptSrc,
        "UInt", 0,
        "Ptr", blend,
        "UInt", 2
    )
}


; ==============================================================================
; GDI HELPERS
; ==============================================================================

CreateDIBHeader(w, h) {

    bi := Buffer(40, 0)

    NumPut("UInt", 40, bi, 0)
    NumPut("Int", w, bi, 4)
    NumPut("Int", -h, bi, 8)
    NumPut("UShort", 1, bi, 12)
    NumPut("UShort", 32, bi, 14)

    return bi
}


; ==============================================================================
; PALETTE APPLY / SAVE
; ==============================================================================

ApplyPalette(idx, save := true) {
    global PalIdx, SettingsFile, Palettes

    PalIdx := idx

    BuildPaletteGlyphs()
    ApplyPaletteTables()

    if (save) {
        try IniWrite(Palettes[idx].name, SettingsFile, "Appearance", "Palette")
    }
}

; Rebuilds every bitmap whose colours come from the palette (creature body,
; limbs, minimised sidebar). Safe to call repeatedly: old bitmaps are freed.
BuildPaletteGlyphs() {
    global Palettes, PalIdx, Glyphs, LimbGlyphs, SidebarGlyphs, BackgroundGlyph
    global hCreatureFont, CellW, CellH

    P := Palettes[PalIdx]

    for g in Glyphs
        DeleteGlyph(g)

    for g in LimbGlyphs
        DeleteGlyph(g)

    for g in SidebarGlyphs
        DeleteGlyph(g)

    if IsSet(BackgroundGlyph)
        DeleteGlyph(BackgroundGlyph)

    Glyphs := []
    LimbGlyphs := []
    SidebarGlyphs := []

    ; Opaque palette background used where dark creature glyphs are omitted.
    ; This keeps the silhouette area filled without drawing any character.
    BackgroundGlyph := CreateGlyphBitmap(" ", P.bg, 255, hCreatureFont, CellW, CellH, P.bg, 255)

    chars := ["O", "0", "@", ":", "·"]

    Loop 5 {
        Glyphs.Push(
            CreateGlyphBitmap(chars[A_Index], P.sh[A_Index], 255, hCreatureFont, CellW, CellH, P.bg, 255)
        )
    }

    Loop 3 {
        LimbGlyphs.Push(
            CreateGlyphBitmap("0", P.sh[1], 255, hCreatureFont, CellW, CellH, 0x101010, 255)
        )
    }

    sChars := ["•", "0", "O", "█"]
    sCols := [P.sh[4], P.sh[3], P.sh[2], P.sh[1]]
    sAlphas := [40, 100, 180, 240]

    Loop 4 {
        SidebarGlyphs.Push(
            CreateGlyphBitmap(sChars[A_Index], sCols[A_Index], sAlphas[A_Index], hCreatureFont, CellW, CellH, 0x101010, 255)
        )
    }
}

; Dialogue text colours + particle/speech-bubble colours. Cached bitmaps that
; used the old colours are freed; they re-create themselves on next use.
ApplyPaletteTables() {
    global Palettes, PalIdx, TextKindCols, PropCols, PanelBg, TextGlyphs, PropGlyphs

    P := Palettes[PalIdx]

    PanelBg := P.bg

    TextKindCols[1] := P.sh[1]
    TextKindCols[2] := P.sh[2]
    TextKindCols[3] := P.sh[4]
    TextKindCols[4] := P.sh[1]
    TextKindCols[5] := P.hi

    PropCols[1] := P.sh[1]
    PropCols[2] := P.sh[2]
    PropCols[3] := P.sh[4]
    PropCols[4] := P.hi

    for key, g in TextGlyphs
        DeleteGlyph(g)

    TextGlyphs.Clear()

    for key, g in PropGlyphs
        DeleteGlyph(g)

    PropGlyphs.Clear()

    ; build the bolt's glyphs now, not mid-strike
    for ch in ["\", "/", "|", "*", "."]
        for kind in [10, 11]
            PropGlyph(ch, kind)

    ; headphones and music notes
    for ch in ["-", "/", "\", "|", "#"]
        for kind in [12, 13]
            PropGlyph(ch, kind)

    for ch in ["~", "*"]
        for kind in [6, 7]
            PropGlyph(ch, kind)
}


CreateGlyphBitmap(
    ch,
    colRef,
    alpha,
    fontHandle,
    cellWidth,
    cellHeight,
    bgCol := 0,
    bgAlpha := 0
) {

    global hDC

    gDC := DllCall(
        "CreateCompatibleDC",
        "Ptr", hDC,
        "Ptr"
    )

    gBI := CreateDIBHeader(
        cellWidth,
        cellHeight
    )

    gBits := 0

    gBM := DllCall(
        "CreateDIBSection",
        "Ptr", gDC,
        "Ptr", gBI,
        "UInt", 0,
        "Ptr*", &gBits,
        "Ptr", 0,
        "UInt", 0,
        "Ptr"
    )

    oldBM := DllCall(
        "SelectObject",
        "Ptr", gDC,
        "Ptr", gBM,
        "Ptr"
    )

    oldFn := DllCall(
        "SelectObject",
        "Ptr", gDC,
        "Ptr", fontHandle,
        "Ptr"
    )

    DllCall(
        "SetBkMode",
        "Ptr", gDC,
        "Int", 1
    )

    DllCall(
        "SetTextColor",
        "Ptr", gDC,
        "UInt", colRef
    )

    rc := Buffer(16, 0)

    NumPut("Int", cellWidth, rc, 8)
    NumPut("Int", cellHeight, rc, 12)

    DllCall(
        "DrawTextW",
        "Ptr", gDC,
        "Str", ch,
        "Int", 1,
        "Ptr", rc,
        "UInt", 0x120
    )

    totalPx := cellWidth * cellHeight

    i := 0

    while (i < totalPx) {

        addr := gBits + (i * 4)

        rgb := NumGet(
            addr,
            0,
            "UInt"
        ) & 0x00FFFFFF

        if (rgb != 0) {

            b := (((rgb >> 16) & 0xFF) * alpha) // 255
            g := (((rgb >> 8) & 0xFF) * alpha) // 255
            r := ((rgb & 0xFF) * alpha) // 255

            NumPut(
                "UInt",
                (alpha << 24) | (b << 16) | (g << 8) | r,
                addr,
                0
            )
        }

        else if (bgAlpha > 0) {

            b := ((bgCol & 0xFF) * bgAlpha) // 255

            g := (
                ((bgCol >> 8) & 0xFF) * bgAlpha
            ) // 255

            r := (
                ((bgCol >> 16) & 0xFF) * bgAlpha
            ) // 255

            NumPut(
                "UInt",
                (bgAlpha << 24) | (b << 16) | (g << 8) | r,
                addr,
                0
            )
        }

        i++
    }

    return {
        dc: gDC,
        bm: gBM,
        oldBM: oldBM,
        oldFn: oldFn
    }
}


; ==============================================================================
; CLEANUP
; ==============================================================================

CleanupGDI(*) {
    global BackendPID

    ; Stop only the backend process started by this script.
    if (BackendPID && ProcessExist(BackendPID)) {
        try ProcessClose(BackendPID)
    }

    if (IsObject(ih))
        ih.Stop()

    for key, g in TextGlyphs
        DeleteGlyph(g)

    for key, g in SelectedTextGlyphs
        DeleteGlyph(g)

    for key, g in PropGlyphs
        DeleteGlyph(g)

    for key, g in SwatchGlyphs
        DeleteGlyph(g)

    global FrameDC, oFrameBM, FrameBM
    global mDC, oFont, hCreatureFont, hPanelFont, hDC

    global Glyphs
    global EyeWhiteGlyph, PupilGlyph
    global LimbGlyphs

    global SidebarDC, oSidebarBM, SidebarBM
    global SidebarGlyphs

    DllCall(
        "SelectObject",
        "Ptr", FrameDC,
        "Ptr", oFrameBM
    )

    DllCall(
        "DeleteObject",
        "Ptr", FrameBM
    )

    DllCall(
        "DeleteDC",
        "Ptr", FrameDC
    )

    DllCall(
        "SelectObject",
        "Ptr", SidebarDC,
        "Ptr", oSidebarBM
    )

    DllCall(
        "DeleteObject",
        "Ptr", SidebarBM
    )

    DllCall(
        "DeleteDC",
        "Ptr", SidebarDC
    )

    for glyph in Glyphs
        DeleteGlyph(glyph)

    if IsSet(BackgroundGlyph)
        DeleteGlyph(BackgroundGlyph)

    DeleteGlyph(EyeWhiteGlyph)
    DeleteGlyph(PupilGlyph)

    for glyph in LimbGlyphs
        DeleteGlyph(glyph)

    for glyph in SidebarGlyphs
        DeleteGlyph(glyph)

    for glyph in UmbGlyphs
        DeleteGlyph(glyph)

    DeleteGlyph(UmbPoleGlyph)

    DllCall(
        "SelectObject",
        "Ptr", mDC,
        "Ptr", oFont
    )
    
    DllCall("DeleteObject", "Ptr", hCreatureFont)
    DllCall("DeleteObject", "Ptr", hPanelFont)
    
    DllCall(
        "DeleteDC",
        "Ptr", mDC
    )

    DllCall(
        "ReleaseDC",
        "Ptr", 0,
        "Ptr", hDC
    )
}


DeleteGlyph(glyph) {

    DllCall(
        "SelectObject",
        "Ptr", glyph.dc,
        "Ptr", glyph.oldBM
    )

    DllCall(
        "SelectObject",
        "Ptr", glyph.dc,
        "Ptr", glyph.oldFn
    )

    DllCall(
        "DeleteObject",
        "Ptr", glyph.bm
    )

    DllCall(
        "DeleteDC",
        "Ptr", glyph.dc
    )
}


; ==============================================================================
; MATH HELPERS
; ==============================================================================

; Points the light at the cursor. Called once per frame before shading.
; Far cursor = light skims in from that side; cursor over him = lit from the front.
UpdateCursorLight(cx, cy) {
    global mx, my, LightX, LightY, LightZ
    global LightFollowCursor, LightInPlane, LightNearDist, LightEase
    global LightSX, LightSY

    global GlintOn, GlintEveryMs, GlintDurMs, LightGlintPos

    t := Mod(A_TickCount, GlintEveryMs)
    LightGlintPos := (GlintOn && t < GlintDurMs) ? -1.15 + 2.3 * (t / GlintDurMs) : -9.0

    if (!LightFollowCursor)
        return

    dx := mx - cx
    dy := my - cy
    d := Sqrt(dx * dx + dy * dy)

    tx := 0.0
    ty := 0.0
    if (d >= 1.0) {
        k := LightInPlane * Min(1.0, d / LightNearDist)
        tx := dx / d * k
        ty := dy / d * k
    }

    LightSX += (tx - LightSX) * LightEase
    LightSY += (ty - LightSY) * LightEase

    LightX := LightSX
    LightY := LightSY
    LightZ := Sqrt(Max(0.0, 1.0 - LightSX * LightSX - LightSY * LightSY))
}

; Faint back-light on the edge facing away from the light, so the dark side keeps
; a readable outline instead of dissolving into the darkest glyph.
BackRim(nx, ny, nz) {
    global LightX, LightY, BackRimStrength
    away := -(nx * LightX + ny * LightY)
    if (away <= 0.0)
        return 0.0
    return away * ((1.0 - nz) ** 3) * BackRimStrength
}

; A narrow diagonal band of extra brightness that sweeps over the lit side now and then.
GlintBoost(nx, ny, dirLight) {
    global LightGlintPos, GlintStrength
    if (LightGlintPos < -1.5 || dirLight <= 0.0)
        return 0.0
    d := Abs((nx - ny) * 0.7071 - LightGlintPos)
    if (d >= 0.16)
        return 0.0
    return (1.0 - d / 0.16) * dirLight * GlintStrength
}

; Smooth, deterministic pseudo-noise for per-cell lighting variation.
CellNoise(x, y, t) {
    v := Sin(x * 12.9898 + y * 78.233 + t * 0.731) * 43758.5453
    return v - Floor(v)
}

; Slow multi-frequency flicker, bounded to roughly -1..1.
LightFlicker(t) =>
    Sin(t * 0.0017) * 0.48
    + Sin(t * 0.0043 + 1.7) * 0.27
    + Sin(t * 0.0101 + 4.2) * 0.12

ATan2(y, x) =>
    DllCall(
        "msvcrt\atan2",
        "Double", y,
        "Double", x,
        "CDecl Double"
    )


Hypot(dx, dy) =>
    Sqrt(dx * dx + dy * dy)


Clamp(val, minV, maxV) =>
    (val < minV)
        ? minV
        : (val > maxV)
            ? maxV
            : val


; ==============================================================================
; INTERACTIONS, MOODS & PROPS
; ==============================================================================

SetMode(name, ms := 0) {
    global Beh
    Beh.mode := name
    Beh.modeStart := A_TickCount
    Beh.modeUntil := ms ? A_TickCount + ms : 0
}

Say(text, kind, ms) {
    global Beh
    Beh.bubble := text
    Beh.bubbleKind := kind
    Beh.bubbleUntil := A_TickCount + ms
}

Ease(cur, target, rate) {
    v := cur + (target - cur) * rate
    return (Abs(target - v) < 0.004) ? target : v
}

InClip(x, y) =>
    Beh.clipOn && x >= Beh.clipL && x <= Beh.clipR && y >= Beh.clipT && y <= Beh.clipB

TimeMood() {
    h := A_Hour + 0
    m := A_Min + 0

    if (h >= 23 || h < 6)
        return "night"

    if (h < 10)
        return "morning"

    if ((h = 11 && m >= 30) || h = 12 || (h = 13 && m < 30))
        return "lunch"

    return "day"
}

StartHop(v) {
    global Beh
    Beh.hopping := true
    Beh.hopV := v
    Beh.hopOff := 0.0
}

ResetBehaviours() {
    global Beh, Parts

    Beh.mode := ""
    Beh.modeUntil := 0
    Beh.still := false
    Beh.noGrab := false

    Beh.sx := 1.0
    Beh.sy := 1.0
    Beh.svx := 0.0
    Beh.svy := 0.0
    Beh.poseX := 1.0
    Beh.poseY := 1.0

    Beh.eyeOpen := 1.0
    Beh.eyeR := 22.0
    Beh.pupilR := 8.0
    Beh.pupilOff := 8.0
    Beh.arc := 0.0
    Beh.tuck := 1.0

    Beh.pet := 0
    Beh.jab := 0
    Beh.hopping := false
    Beh.hopOff := 0.0

    Beh.clipOn := false
    Beh.hsPhase := 0
    Beh.hsHwnd := 0

    Beh.shelterOn := false

    Beh.bubble := ""
    Beh.umb := 0.0
    Beh.pad := 0

    Parts.Length := 0
}


; ------------------------------------------------------------------------------
; Reactions to the mouse button (called from UpdateLoop's grab logic)
; ------------------------------------------------------------------------------

OnGrabStart() {
    global Beh, mx, my

    Beh.downTick := A_TickCount
    Beh.downX := mx
    Beh.downY := my
    Beh.mvx := 0.0
    Beh.mvy := 0.0
    Beh.pet := 0
    Beh.hopping := false
    Beh.hopOff := 0.0

    if (Beh.mode = "sleep")
        StartWake()
    else
        SetMode("")
}

OnGrabRelease() {
    global Beh, mx, my, VelX, VelY
    global FlingMinSpeed, FlingMaxSpeed, DoubleClickMs, DragPathLength

    now := A_TickCount
    held := now - Beh.downTick
    moved := Hypot(mx - Beh.downX, my - Beh.downY)
    speed := Hypot(Beh.mvx, Beh.mvy)

    if (held < 320 && moved < 10 && DragPathLength < 14) {

        VelX := 0.0
        VelY := 0.0

        if (now - Beh.lastClick <= DoubleClickMs) {
            Beh.lastClick := 0
            React("double")
        } else {
            Beh.lastClick := now
            React("single")
        }

        return true
    }

    if (speed >= FlingMinSpeed) {

        VelX := Clamp(Beh.mvx * 1.1, -FlingMaxSpeed, FlingMaxSpeed)
        VelY := Clamp(Beh.mvy * 1.1, -FlingMaxSpeed, FlingMaxSpeed)

        Beh.bounces := 0
        SetMode("fling")

        return true
    }

    return false
}

React(kind) {
    global Beh

    if (kind = "single") {
        Beh.svx := 0.22
        Beh.svy := -0.24
        SetMode("startled", 700)
        Say("!", 7, 700)
    }
    else if (kind = "double") {
        Beh.svx := 0.30
        Beh.svy := -0.32
        StartHop(-11.0)
        SetMode("startled", 1100)
        Say("!!", 7, 1100)
    }
    else if (kind = "found") {
        Beh.svx := 0.25
        Beh.svy := -0.25
        StartHop(-9.0)
        SetMode("startled", 1000)
        Say("found me!", 6, 1400)
    }
}

GetAnnoyed() {
    global Beh

    SetMode("annoyed", 3500)
    Beh.pet := 0
    Beh.fleeUntil := A_TickCount + 1300
    Say("#@!", 7, 1800)
}

StartWake() {
    global Beh

    SetMode("wake", 1500)
    Say((Beh.mood = "night") ? "*yaaawn*" : "*stretch*", 2, 1400)
    Beh.hopping := false
}

StartDust() {
    global Beh, VelX, VelY

    VelX := 0.0
    VelY := 0.0
    SetMode("dust", 1700)
}


; ------------------------------------------------------------------------------
; Flinging: drift, bounce off the screen edges, then dust himself off
; ------------------------------------------------------------------------------

FlingStep() {
    global Beh, CenterX, CenterY, VelX, VelY
    global WorkLeft, WorkRight, WorkTop, WorkBottom, BodyRadius, BounceDamping

    CenterX += VelX
    CenterY += VelY

    VelX *= 0.985
    VelY *= 0.985

    wallL := WorkLeft + BodyRadius
    wallR := WorkRight - BodyRadius
    wallT := WorkTop + BodyRadius
    wallB := WorkBottom - BodyRadius

    if (CenterX < wallL) {
        CenterX := wallL
        Impact(true, Abs(VelX), wallL - 4, CenterY)
        VelX := Abs(VelX) * BounceDamping
    }
    else if (CenterX > wallR) {
        CenterX := wallR
        Impact(true, Abs(VelX), wallR + 4, CenterY)
        VelX := -Abs(VelX) * BounceDamping
    }

    if (CenterY < wallT) {
        CenterY := wallT
        Impact(false, Abs(VelY), CenterX, wallT - 4)
        VelY := Abs(VelY) * BounceDamping
    }
    else if (CenterY > wallB) {
        CenterY := wallB
        Impact(false, Abs(VelY), CenterX, wallB + 4)
        VelY := -Abs(VelY) * BounceDamping
    }

    if (Hypot(VelX, VelY) < 2.0 && A_TickCount - Beh.modeStart > 250)
        StartDust()
}

Impact(verticalWall, spd, hitX, hitY) {
    global Beh

    if (spd < 2.5)
        return

    squash := -Min(0.40, spd * 0.022)
    bulge := Min(0.30, spd * 0.016)

    if (verticalWall) {
        Beh.svx += squash
        Beh.svy += bulge
    } else {
        Beh.svy += squash
        Beh.svx += bulge
    }

    Beh.bounces += 1

    Loop 4
        AddPart(hitX, hitY + Random(-18, 18), Random(-10, 10) / 10.0, Random(-10, 10) / 10.0, 0.02, Random(14, 24), ".", 2)
}


; ------------------------------------------------------------------------------
; Window Helpers (Shelter & Hide and Seek)
; ------------------------------------------------------------------------------

GetVisibleRect(hwnd, &l, &t, &r, &b) {
    rc := Buffer(16, 0)

    ; DWMWA_EXTENDED_FRAME_BOUNDS = 9 (the visible frame, without the shadow)
    ok := DllCall("dwmapi\DwmGetWindowAttribute", "Ptr", hwnd, "UInt", 9, "Ptr", rc, "UInt", 16, "UInt")

    if (ok = 0) {
        l := NumGet(rc, 0, "Int")
        t := NumGet(rc, 4, "Int")
        r := NumGet(rc, 8, "Int")
        b := NumGet(rc, 12, "Int")
    } else {
        WinGetPos(&x, &y, &w, &h, "ahk_id " hwnd)
        l := x
        t := y
        r := x + w
        b := y + h
    }
}

GetShelterWindow(&l, &t, &r, &b) {
    global Hwnd, SidebarHwnd, BodyRadius

    try {
        target := WinExist("A")

        if (!target || target = Hwnd || target = SidebarHwnd)
            return false

        cls := WinGetClass("ahk_id " target)

        if (cls = "Progman" || cls = "WorkerW" || cls = "Shell_TrayWnd" || cls = "Shell_SecondaryTrayWnd")
            return false

        ; Must be normal state (0 = neither minimised nor maximised)
        if (WinGetMinMax("ahk_id " target) != 0)
            return false

        GetVisibleRect(target, &l, &t, &r, &b)

        ; Ensure the window is big enough to actually shelter under
        if ((r - l) < (BodyRadius * 2 + 40) || (b - t) < (BodyRadius * 2 + 50))
            return false

        return true
    } catch {
        return false
    }
}

TryStartHide() {
    global Beh, CenterX, CenterY, BodyRadius, WorkLeft, WorkRight, Hwnd

    try {
        target := WinExist("A")

        if (!target || target = Hwnd)
            return false

        cls := WinGetClass("ahk_id " target)

        if (cls = "Progman" || cls = "WorkerW" || cls = "Shell_TrayWnd" || cls = "Shell_SecondaryTrayWnd")
            return false

        if (WinGetMinMax("ahk_id " target) != 0)
            return false

        GetVisibleRect(target, &l, &t, &r, &b)
    } catch {
        return false
    }

    if (r - l < 260 || b - t < 200)
        return false

    need := 2 * BodyRadius + 20
    leftOk := (l - WorkLeft) >= need
    rightOk := (WorkRight - r) >= need

    if (!leftOk && !rightOk)
        return false

    if (leftOk && rightOk)
        side := (CenterX < (l + r) / 2) ? -1 : 1
    else
        side := rightOk ? 1 : -1

    Beh.hsHwnd := target
    Beh.hsSide := side
    Beh.hsY := CenterY
    Beh.hsPhase := 1
    Beh.hsPeeks := 0
    Beh.hopping := false
    Beh.pet := 0
    Beh.clipOn := false

    SetMode("hide")
    return true
}

EndHide() {
    global Beh, HideSeekMinMs, HideSeekMaxMs

    Beh.clipOn := false
    Beh.hsPhase := 0
    Beh.hsHwnd := 0
    Beh.nextHide := A_TickCount + Random(HideSeekMinMs, HideSeekMaxMs)

    SetMode("")
}

EaseTo(tx, ty, rate, maxStep) {
    global CenterX, CenterY, VelX, VelY

    dx := (tx - CenterX) * rate
    dy := (ty - CenterY) * rate
    d := Hypot(dx, dy)

    if (d > maxStep) {
        dx *= maxStep / d
        dy *= maxStep / d
    }

    CenterX += dx
    CenterY += dy
    VelX := 0.0
    VelY := 0.0
}

HideStep() {
    global Beh, CenterX, CenterY, BodyRadius

    hw := "ahk_id " Beh.hsHwnd

    if (!WinExist(hw) || WinGetMinMax(hw) != 0) {
        EndHide()
        return
    }

    GetVisibleRect(Beh.hsHwnd, &l, &t, &r, &b)

    if (r - l < 200 || b - t < 170) {
        EndHide()
        return
    }

    Beh.clipL := l
    Beh.clipT := t
    Beh.clipR := r
    Beh.clipB := b

    side := Beh.hsSide

    outX  := (side > 0) ? r + BodyRadius + 10 : l - BodyRadius - 10
    hideX := (side > 0) ? r - BodyRadius - 12 : l + BodyRadius + 12
    peekX := (side > 0) ? r - BodyRadius * 0.12 : l + BodyRadius * 0.12

    ; keep clear of the bottom so his dangling limbs stay hidden too
    y := Clamp(Beh.hsY, t + BodyRadius + 8, b - BodyRadius - 52)

    now := A_TickCount
    ph := Beh.hsPhase

    if (ph = 1) {                       ; walk to just outside the window edge
        EaseTo(outX, y, 0.06, 15)

        if (Hypot(outX - CenterX, y - CenterY) < 10) {
            Beh.hsPhase := 2
            Beh.clipOn := true
        }
    }
    else if (ph = 2) {                  ; slide in behind it
        EaseTo(hideX, y, 0.12, 12)

        if (Abs(hideX - CenterX) < 2 && Abs(y - CenterY) < 3) {
            Beh.hsPhase := 3
            Beh.hsUntil := now + Random(1800, 3600)
        }
    }
    else if (ph = 3) {                  ; hidden
        EaseTo(hideX, y, 0.20, 14)

        if (now >= Beh.hsUntil) {
            if (Beh.hsPeeks >= 3)
                Beh.hsPhase := 5
            else {
                Beh.hsPhase := 4
                Beh.hsUntil := now + Random(1500, 2800)
            }
        }
    }
    else if (ph = 4) {                  ; peeking out (pupil follows the cursor)
        EaseTo(peekX, y, 0.10, 8)

        ; duck back if the cursor comes charging at him
        if (Beh.msp > 22 && Hypot(Beh.lastMx - CenterX, Beh.lastMy - CenterY) < 160) {
            Beh.hsPeeks += 1
            Beh.hsPhase := 3
            Beh.hsUntil := now + Random(2200, 4000)
            Say("!", 7, 600)
        }
        else if (now >= Beh.hsUntil) {
            Beh.hsPeeks += 1
            Beh.hsPhase := 3
            Beh.hsUntil := now + Random(1600, 3400)
        }
    }
    else if (ph = 5) {                  ; done playing: come back out
        EaseTo(outX, y, 0.08, 10)

        clear := (side > 0) ? (CenterX - BodyRadius >= r) : (CenterX + BodyRadius <= l)

        if (clear)
            EndHide()
    }
}


; ------------------------------------------------------------------------------
; Weather (asks the Python backend; see the note about __WEATHER__)
; ------------------------------------------------------------------------------

PollWeather() {
    global Beh, BackendReady, WeatherPollMs

    if (!BackendReady) {
        SetTimer(PollWeather, -20000)
        return
    }

    reply := ""

    try {
        whr := ComObject("WinHttp.WinHttpRequest.5.1")
        whr.SetTimeouts(500, 500, 1500, 3000)
        whr.Open("POST", "http://127.0.0.1:8765", false)
        whr.SetRequestHeader("Content-Type", "text/plain; charset=utf-8")
        whr.Send("__WEATHER__")

        if (whr.Status = 200)
            reply := Trim(whr.ResponseText)
    }

    
    ; Detect rain separately from thunderstorms.
    Beh.raining := false
    Beh.stormy := false
    Beh.windy := false

    if RegExMatch(reply, "i)\b(rain|raining|rainy|drizzle|showers)\b")
        Beh.raining := true

    if RegExMatch(reply, "i)\b(thunder|thunderstorm|lightning|storm)\b")
        Beh.stormy := true

    ; Detect strong wind.
    windMatch := ""
    hasWindSpeed := RegExMatch(reply, "i)wind speeds of\s+([\d.]+)", &windMatch)

    if hasWindSpeed {
        windSpeed := Number(windMatch[1])
        if (windSpeed >= 25)
            Beh.windy := true
    }

    if RegExMatch(reply, "i)\b(windy|breezy|gusty|gale)\b")
        Beh.windy := true

    
    SetTimer(PollWeather, -WeatherPollMs)
}


; ------------------------------------------------------------------------------
; Reminders, timers, alarms and pomodoro. The Python backend keeps the queue;
; this just asks for anything that has come due.
;
; Deliberately does NOT open the chat panel: while it is open, Enter, Esc, Ctrl+C,
; Ctrl+V, Backspace and the arrow keys are captured system-wide, so popping it up
; unprompted would hijack whatever the user is typing in another app. Instead the
; text goes to a Windows notification and into the chat history for later.
; ------------------------------------------------------------------------------

PollDueReminders() {
    global BackendReady, DuePollMs, DueRequest, DueRequestBusy
    if (BackendReady && !DueRequestBusy) {
        try {
            whr := ComObject("WinHttp.WinHttpRequest.5.1")
            whr.SetTimeouts(500, 500, 1500, 3000)
            whr.Open("GET", "http://127.0.0.1:8765/due", true)
            DueRequest := whr
            DueRequestBusy := true
            whr.Send()
            SetTimer(FinishDueReminderPoll, 100)
        } catch {
            DueRequest := 0
            DueRequestBusy := false
        }
    }
    SetTimer(PollDueReminders, -DuePollMs)
}

FinishDueReminderPoll() {
    global DueRequest, DueRequestBusy
    if (!DueRequestBusy || !IsObject(DueRequest)) {
        SetTimer(FinishDueReminderPoll, 0)
        return
    }
    try {
        if (!DueRequest.WaitForResponse(0))
            return
        text := (DueRequest.Status = 200) ? Trim(DueRequest.ResponseText, " `t`r`n") : ""
        DueRequest := 0
        DueRequestBusy := false
        SetTimer(FinishDueReminderPoll, 0)
        if (text != "")
            AnnounceReminder(text)
    } catch {
        DueRequest := 0
        DueRequestBusy := false
        SetTimer(FinishDueReminderPoll, 0)
    }
}

AnnounceReminder(text) {
    global Beh, FlightState, ReminderAwakeUntil

    ; Keep it in the chat so it can be re-read later.
    AppendDialogueMessage("observer", text)

    ; Windows notification carries the full text (the toast limit is ~250 chars).
    TrayTip(SubStr(StrReplace(text, "`n", " | "), 1, 240), "Observer", "Iconi")

    ; If he is on the desktop, wake him up and have him say so.
    if (FlightState = 0) {
        ReminderAwakeUntil := A_TickCount + 60000

        if (Beh.mode = "sleep")
            StartWake()

        Say("ding!", 6, 6000)
    }
}


; ------------------------------------------------------------------------------
; Particles (hearts, zzz, dust, rain, lightning)
; ------------------------------------------------------------------------------

AddPart(x, y, vx, vy, g, life, txt, kind, rain := false, blockWindow := false) {
    global Parts

    if (Parts.Length < 90)
        Parts.Push({x: x, y: y, vx: vx, vy: vy, g: g, life: life, txt: txt, kind: kind, rain: rain, blockWindow: blockWindow})
}

UpdateParticles() {
    global Beh, Parts

    i := Parts.Length

    while (i >= 1) {

        p := Parts[i]

        p.x += p.vx
        p.y += p.vy
        p.vy += p.g
        p.life -= 1

        dead := (p.life <= 0)

        ; rain stops at the umbrella and splashes
        if (!dead && p.rain && Beh.umb > 0.85 && p.y >= Beh.cvT && p.x >= Beh.cvL && p.x <= Beh.cvR) {
            dead := true
            AddPart(p.x, Beh.cvT, Random(-8, 8) / 10.0, -0.8, 0.12, 8, ".", 5)
        }

        ; Rain splashes on the top edge of the sheltering window.
        if (!dead && p.rain && Beh.shelterOn && p.y >= Beh.shelterT && p.y <= Beh.shelterT + 14 && p.x >= Beh.shelterL && p.x <= Beh.shelterR) {
            dead := true
            AddPart(p.x, Beh.shelterT - 2, Random(-12, 12) / 10.0, -Random(10, 18) / 10.0, 0.14, 10, ".", 5)
        }

        ; Lightning particles are stopped by the visible window rectangle too.
        if (!dead && p.blockWindow && Beh.shelterOn
            && p.x >= Beh.shelterL && p.x <= Beh.shelterR
            && p.y >= Beh.shelterT && p.y <= Beh.shelterB)
            dead := true

        if (dead)
            Parts.RemoveAt(i)

        i--
    }
}

SpawnZ() {
    global CenterX, CenterY, BodyRadius, TickCount
    AddPart(CenterX + BodyRadius * 0.6, CenterY - BodyRadius * 0.6, 0.35, -0.45, 0, 95, (Mod(TickCount // 60, 2) = 0) ? "z" : "Z", 2)
}

SpawnDust() {
    global CenterX, CenterY
    chars := "*.+"
    AddPart(CenterX + Random(-40, 40), CenterY + Random(-30, 30), Random(-15, 15) / 10.0, Random(-12, 2) / 10.0, 0.02, Random(18, 32), SubStr(chars, Random(1, 3), 1), 2)
}


; ------------------------------------------------------------------------------
; Per-frame brain (called from UpdateLoop while the creature is on the desktop)
; ------------------------------------------------------------------------------

StepBehaviour(mouseVx, mouseVy) {
    global Beh, Parts, CenterX, CenterY, VelX, VelY, Music
    global BodyRadius, CharW, CharH, mx, my, IsGrabbed, TickCount, Limbs
    global SleepIdleMs, PetSlowSpeed, PetNeedFrames, JabSpeed, JabsToAnnoy
    global BoundLeft, BoundRight, BoundTop, BoundBottom
    global HideSeekMinMs, HideSeekMaxMs, ReminderAwakeUntil

    now := A_TickCount
    lDown := GetKeyState("LButton", "P")
    speed := Hypot(mouseVx, mouseVy)
    dist := Hypot(mx - CenterX, my - CenterY)

    try MusicUpdate(now)

    Beh.msp := speed
    Beh.lastMx := mx
    Beh.lastMy := my

    if (!lDown)
        Beh.noGrab := false

    ; ---- time of day ----------------------------------------------------------
    if (now >= Beh.moodCheck) {
        Beh.moodCheck := now + 15000
        Beh.mood := (Beh.moodForce != "") ? Beh.moodForce : TimeMood()
    }

    spT := (Beh.mood = "night") ? 0.55
         : (Beh.mood = "morning") ? 1.35
         : (Beh.mood = "lunch") ? 0.95
         : 1.0

    ; listening to music: he settles down and drifts around much less
    if (Music.on)
        spT *= 0.3

    Beh.speed := Ease(Beh.speed, spT, 0.02)

    ; ---- rain / thunder / wind -----------------------------------------------
    stormOn := Beh.stormy || Beh.thunderForce
    ; A thunderstorm includes rain for the creature's umbrella and rain effects.
    rainOn := Beh.raining || Beh.rainForce || stormOn
    windOn := Beh.windy || Beh.windForce
    weatherShelter := rainOn || stormOn || windOn
    sl := 0, st := 0, sr := 0, sb := 0

    if (weatherShelter && Beh.mode = "" && !IsGrabbed && GetShelterWindow(&sl, &st, &sr, &sb)) {
        Beh.shelterOn := true
        Beh.shelterL := sl
        Beh.shelterT := st
        Beh.shelterR := sr
        Beh.shelterB := sb
    } else {
        Beh.shelterOn := false
    }

    ; In wind, shelter beside the window rather than underneath it. Choose the
    ; nearer side and keep the target just outside the visible frame.
    Beh.windShelterOn := false
    if (windOn && Beh.shelterOn && Beh.mode = "" && !IsGrabbed) {
        side := (CenterX < (sl + sr) / 2) ? -1 : 1
        sideX := (side < 0) ? sl - BodyRadius - 10 : sr + BodyRadius + 10
        if (sideX > BoundLeft && sideX < BoundRight) {
            Beh.windShelterOn := true
            Beh.windShelterSide := side
            Beh.windShelterX := sideX
            Beh.windShelterY := Clamp(CenterY, Max(BoundTop + BodyRadius, st + BodyRadius), Min(BoundBottom - BodyRadius, sb - BodyRadius))
        }
    }

    ; Obvious lightning bolts strike close beside the creature during storms.
    if (stormOn && now >= Beh.nextLightning) {
        Beh.nextLightning := now + Random(5000, 9000)
        Beh.lightningStart := now
        Beh.lightningUntil := now + Random(260, 340)
        Beh.lightningSide := (Random(0, 1) = 0) ? -1 : 1
        Beh.lightningX := CenterX + Beh.lightningSide * (BodyRadius + Random(30, 60))
        ; strike from high above him, down towards the ground
        Beh.lightningY := Max(BoundTop - 60, CenterY - 130)
        Beh.bolt := GenBolt()
    }

    ; Wind gusts push him sideways and slightly upward; sheltered creatures
    ; are protected from most of the force.
    if (windOn && Beh.mode = "" && !IsGrabbed && Mod(TickCount, 3) = 0) {
        gust := Sin(TickCount * 0.075) * 0.55 + Random(-20, 20) / 100.0
        VelX += gust * (Beh.windShelterOn ? 0.12 : 0.75)
        VelY -= Abs(gust) * (Beh.windShelterOn ? 0.02 : 0.10)
    }

    ; Keep the umbrella closed whenever the creature is taking shelter,
    ; including during thunderstorms.
    wantUmb := (rainOn && !Beh.shelterOn && !Beh.windShelterOn)
    Beh.umb := Ease(Beh.umb, wantUmb ? 1.0 : 0.0, 0.08)

    n := Ceil((2 * BodyRadius + 36) / CharW)

    if (Mod(n, 2) = 0)
        n += 1

    Beh.umbN := n
    hand := Limbs[2]
    swayY := hand.y - (CenterY + hand.cfg.offsetY - 34)

    ; Keep the hand anchor unlocked so the pole stays glued to the moving limb
    Beh.hX := hand.x
    Beh.hY := hand.y

    ; Lock only the canopy to the screen text grid
    centerCol := Round((hand.x - WorkLeft) / CharW)
    halfCols := (n - 1) // 2

    Beh.cvC := WorkLeft + (centerCol - 0.5) * CharW
    Beh.cvL := WorkLeft + (centerCol - 1 - halfCols) * CharW
    Beh.cvR := Beh.cvL + n * CharW

    rawTopY := CenterY - BodyRadius * Beh.sy - 4 * CharH - (1.0 - Beh.umb) * 60 + 4 + swayY * 0.5
    topRow := Round((rawTopY - WorkTop) / CharH) + 1
    Beh.cvT := WorkTop + (topRow - 1) * CharH

    if (rainOn && Random(1, 10) <= 6) {
        if (Beh.shelterOn)
            AddPart(CenterX + Random(-140, 140), Beh.shelterT - 75, -0.4, Random(60, 85) / 10.0, 0, 40, "|", 5, true)
        else
            AddPart(CenterX + Random(-140, 140), Beh.cvT - 70, -0.4, Random(60, 85) / 10.0, 0, 40, "|", 5, true)
    }

    ; ---- idle sleep / waking --------------------------------------------------
    idle := A_TimeIdle
    limit := (Beh.mood = "night") ? SleepIdleMs * 0.4 : SleepIdleMs

    if (Beh.mode = "" && idle >= limit && !IsGrabbed && now >= ReminderAwakeUntil) {
        SetMode("sleep")
        Beh.sleepGrace := now + 600
    }
    else if (Beh.mode = "sleep" && idle < 700 && now >= Beh.sleepGrace)
        StartWake()

    ; ---- petting and jabbing ----------------------------------------------------
    over := (dist < BodyRadius) && !lDown && !IsGrabbed

    if ((Beh.mode = "" || Beh.mode = "pet") && over) {

        if (speed >= JabSpeed) {

            Beh.pet := Max(0, Beh.pet - 6)

            if (now - Beh.lastJab > 220) {

                Beh.lastJab := now

                if (now - Beh.jabTick > 1800)
                    Beh.jab := 0

                Beh.jab += 1
                Beh.jabTick := now

                Beh.svx += 0.10
                Beh.svy -= 0.14

                if (Beh.jab >= JabsToAnnoy) {
                    Beh.jab := 0
                    GetAnnoyed()
                }
            }
        }
        else if (speed <= PetSlowSpeed)
            Beh.pet := Min(Beh.pet + 1, PetNeedFrames + 60)
        else
            Beh.pet := Max(0, Beh.pet - 2)
    }
    else
        Beh.pet := Max(0, Beh.pet - 3)

    if (Beh.mode = "" && Beh.pet >= PetNeedFrames)
        SetMode("pet")
    else if (Beh.mode = "pet" && Beh.pet < 10)
        SetMode("")

    ; ---- mood events (only while he is just hanging about) -------------------------
    if (Beh.mode = "") {

        if (Beh.mood = "morning" && now >= Beh.nextHop) {

            Beh.nextHop := now + Random(9000, 18000)

            if (!Beh.hopping)
                StartHop(-8.0)
        }
        else if (Beh.mood = "lunch" && now >= Beh.nextGrumble) {

            Beh.nextGrumble := now + Random(14000, 28000)

            Beh.svy -= 0.20
            Beh.svx += 0.12
            Beh.kick2 := now + 380

            Say("grrr...", 7, 1800)
        }
        else if (Beh.mood = "night") {

            if (now >= Beh.nextBlink) {
                Beh.nextBlink := now + Random(3500, 8000)
                Beh.blinkUntil := now + 320
            }

            if (now >= Beh.nextYawn) {
                Beh.nextYawn := now + Random(40000, 90000)
                Beh.yawnUntil := now + 1900
                Say("~yaaawn~", 2, 1900)
            }
        }
    }

    if (Beh.kick2 && now >= Beh.kick2) {
        Beh.kick2 := 0
        Beh.svy -= 0.16
        Beh.svx += 0.10
    }

    ; ---- timed modes expire -----------------------------------------------------
    if (Beh.modeUntil && now >= Beh.modeUntil)
        SetMode("")

    ; ---- hide and seek ------------------------------------------------------------
    if (Beh.mode = "hide") {

        if (lDown && !Beh.prevL && dist < BodyRadius * 1.2 && !InClip(mx, my)) {
            EndHide()
            Beh.noGrab := true
            React("found")
        }
    }
    else if (Beh.mode = "" && now >= Beh.nextHide) {

        Beh.nextHide := now + Random(20000, 40000)      ; retry soon if it can't start

        if (idle < 15000 && !IsGrabbed && Beh.pet < 5 && TryStartHide())
            Beh.nextHide := now + Random(HideSeekMinMs, HideSeekMaxMs)
    }

    ; ---- hopping (morning energy, double-click) ----------------------------------------
    if (Beh.hopping) {

        CenterY += Beh.hopV
        Beh.hopOff += Beh.hopV
        Beh.hopV += 0.85

        if (Beh.hopOff >= 0) {
            CenterY -= Beh.hopOff
            Beh.hopOff := 0.0
            Beh.hopping := false
            Beh.svy := -0.18
            Beh.svx := 0.14
        }
    }

    ; ---- annoyed: huff away from the cursor ------------------------------------------------
    if (Beh.mode = "annoyed" && now < Beh.fleeUntil && dist > 1) {
        VelX += (CenterX - mx) / dist * 0.45
        VelY += (CenterY - my) / dist * 0.45
        CenterX := Clamp(CenterX, BoundLeft, BoundRight)
        CenterY := Clamp(CenterY, BoundTop, BoundBottom)
    }

    ; ---- pose targets for the current mode ----------------------------------------------------
    pX := 1.0
    pY := 1.0
    eT := 1.0
    aT := 0.0
    prT := 8.0
    poT := 8.0
    erT := 22.0
    tkT := 1.0

    mode := Beh.mode

    if (mode = "pet") {
        wob := Sin(TickCount * 0.30)
        pX := 1.07 + 0.025 * wob
        pY := 0.88 - 0.025 * wob
        eT := 0.0
        aT := 1.0
        tkT := 0.6

    }
    else if (mode = "annoyed") {
        pX := 1.05 + 0.025 * Sin(TickCount * 1.9)
        pY := 0.95
        eT := 0.5
        prT := 5.0
        tkT := 0.8
    }
    else if (mode = "startled") {
        pX := 0.96
        pY := 1.06
        erT := 25.0
        prT := 4.5
        poT := 13.0
        tkT := 1.5
    }
    else if (mode = "fling") {
        erT := 24.0
        prT := 5.0
        poT := 10.0
        tkT := 1.4
    }
    else if (mode = "dust") {
        pX := 1.0 + 0.07 * Sin(TickCount * 0.9)
        eT := (now - Beh.modeStart < 800) ? 0.5 : 1.0
        tkT := 1.2

        for limb in Limbs {
            limb.x += Sin(TickCount * 0.8 + A_Index * 1.7) * 2.5
            limb.y += Cos(TickCount * 0.7 + A_Index) * 2.0
        }

        if (Mod(TickCount, 3) = 0)
            SpawnDust()
    }
    else if (mode = "sleep") {
        br := Sin(TickCount * 0.05)
        pX := 1.10 - 0.015 * br
        pY := 0.78 + 0.03 * br
        eT := 0.0
        tkT := 0.3

        if (Mod(TickCount, 60) = 0)
            SpawnZ()
    }
    else if (mode = "wake") {

        if (now - Beh.modeStart < 700) {       ; big stretch with eyes squeezed shut
            pX := 0.86
            pY := 1.30
            eT := 0.0
            aT := 0.6
            tkT := 1.7
        }
    }
    else if (mode = "") {

        if (Beh.mood = "night") {

            eT := (now < Beh.blinkUntil) ? 0.0 : 0.62

            if (now < Beh.yawnUntil) {
                eT := 0.0
                pX := 0.95
                pY := 1.12
                tkT := 1.5
            } else
                pY := 0.97
        }
        else if (Beh.mood = "morning") {
            b := Sin(TickCount * 0.14)
            pY := 1.0 + 0.035 * b
            pX := 1.0 - 0.02 * b
        }
    }

    ; A lightning flash briefly makes him look up/startled.
    if (stormOn && now < Beh.lightningUntil) {
        eT := 0.0
        prT := 5.0
        poT := 12.0
    }

    ; Listening to music: eyes go relaxed, headphones slide on (and off again).
    hpT := (Music.on && mode != "sleep" && mode != "wake" && mode != "hide") ? 1.0 : 0.0

    Beh.hpV += (hpT - Beh.hp) * 0.14
    Beh.hpV *= 0.74
    Beh.hp += Beh.hpV
    Beh.hp := Clamp(Beh.hp, 0.0, 1.3)

    if (Abs(Beh.hp - hpT) < 0.002 && Abs(Beh.hpV) < 0.002) {
        Beh.hp := hpT
        Beh.hpV := 0.0
    }

    if (mode = "" && Music.on && Beh.hp > 0.6) {
        eT := 0.0       ; eyes shut, enjoying the music while he bobs
        aT := 0.5       ; slightly arched = content
    }

    ; ---- ease the face, then spring the body ----------------------------------------------------
    Beh.eyeOpen  := Ease(Beh.eyeOpen, eT, 0.25)
    Beh.arc      := Ease(Beh.arc, aT, 0.20)
    Beh.pupilR   := Ease(Beh.pupilR, prT, 0.30)
    Beh.pupilOff := Ease(Beh.pupilOff, poT, 0.30)
    Beh.eyeR     := Ease(Beh.eyeR, erT, 0.30)
    Beh.tuck     := Ease(Beh.tuck, tkT, 0.12)

    Beh.poseX := pX
    Beh.poseY := pY

    Beh.svx += (pX - Beh.sx) * 0.20
    Beh.svx *= 0.80
    Beh.sx += Beh.svx

    Beh.svy += (pY - Beh.sy) * 0.20
    Beh.svy *= 0.80
    Beh.sy += Beh.svy

    Beh.sx := Clamp(Beh.sx, 0.55, 1.5)
    Beh.sy := Clamp(Beh.sy, 0.55, 1.5)

    if (Abs(Beh.sx - pX) < 0.0015 && Abs(Beh.svx) < 0.0015) {
        Beh.sx := pX
        Beh.svx := 0.0
    }

    if (Abs(Beh.sy - pY) < 0.0015 && Abs(Beh.svy) < 0.0015) {
        Beh.sy := pY
        Beh.svy := 0.0
    }

    ; ---- movement flag read by UpdateLoop ------------------------------------------------------------
    Beh.still := (mode = "sleep" || mode = "wake" || mode = "pet" || mode = "dust" || mode = "startled" || Beh.pet > 6)

    ; ---- particles, speech bubble, render padding -----------------------------------------------------------
    UpdateParticles()

    if (Beh.bubble != "" && now >= Beh.bubbleUntil)
        Beh.bubble := ""

    Beh.pad := (Parts.Length > 0 || Beh.umb > 0.02 || Beh.bubble != "") ? 110 : 0
    if (now < Beh.lightningUntil)
        Beh.pad := 130
    if (now < Beh.clockUntil)
        Beh.pad := Max(Beh.pad, 110)
    if (Beh.hp > 0.02 && Abs(Beh.hp - 1.0) > 0.02)
        Beh.pad := Max(Beh.pad, 130)

    Beh.prevL := lDown
}


; ------------------------------------------------------------------------------
; Props: transparent glyphs blended over the creature
; ------------------------------------------------------------------------------

CreatePropGlyph(ch, colRef, fontHandle, cellWidth, cellHeight) {

    global hDC

    gDC := DllCall("CreateCompatibleDC", "Ptr", hDC, "Ptr")
    gBI := CreateDIBHeader(cellWidth, cellHeight)
    gBits := 0

    gBM := DllCall(
        "CreateDIBSection",
        "Ptr", gDC,
        "Ptr", gBI,
        "UInt", 0,
        "Ptr*", &gBits,
        "Ptr", 0,
        "UInt", 0,
        "Ptr"
    )

    oldBM := DllCall("SelectObject", "Ptr", gDC, "Ptr", gBM, "Ptr")
    oldFn := DllCall("SelectObject", "Ptr", gDC, "Ptr", fontHandle, "Ptr")

    DllCall("SetBkMode", "Ptr", gDC, "Int", 1)
    DllCall("SetTextColor", "Ptr", gDC, "UInt", 0x00FFFFFF)

    rc := Buffer(16, 0)
    NumPut("Int", cellWidth, rc, 8)
    NumPut("Int", cellHeight, rc, 12)

    DllCall("DrawTextW", "Ptr", gDC, "Str", ch, "Int", 1, "Ptr", rc, "UInt", 0x120)

    cr := colRef & 0xFF
    cg := (colRef >> 8) & 0xFF
    cb := (colRef >> 16) & 0xFF

    totalPx := cellWidth * cellHeight
    i := 0

    while (i < totalPx) {

        addr := gBits + (i * 4)
        v := NumGet(addr, 0, "UInt") & 0x00FFFFFF

        if (v != 0) {

            cov := Max(v & 0xFF, (v >> 8) & 0xFF, (v >> 16) & 0xFF)

            pr := (cr * cov) // 255
            pg := (cg * cov) // 255
            pb := (cb * cov) // 255

            NumPut("UInt", (cov << 24) | (pr << 16) | (pg << 8) | pb, addr, 0)
        }

        i++
    }

    return {dc: gDC, bm: gBM, oldBM: oldBM, oldFn: oldFn}
}

PropGlyph(ch, kind) {

    global PropGlyphs, PropCols, hCreatureFont, CellW, CellH

    key := ch "|" kind

    if (PropGlyphs.Has(key))
        return PropGlyphs[key]

    if (kind = 13) {
        ; headphone cups: opaque, with a solid backing behind the "#" so the body never shows through
        g := CreateGlyphBitmap(ch, 0x00333333, 255, hCreatureFont, CellW, CellH, PropCols[13], 255)
    } else
        g := CreatePropGlyph(ch, PropCols[kind], hCreatureFont, CellW, CellH)
    PropGlyphs[key] := g

    return g
}

DrawStr(str, x, y, kind, winX, winY, winW, winH, clipCheck := false) {

    global FrameDC, CharW, CharH, CellW, CellH

    ly := Round(y) - winY

    if (ly < 0 || ly > winH - CharH)
        return

    Loop Parse, str {

        ch := A_LoopField

        if (ch = " ")
            continue

        cx := x + (A_Index - 1) * CharW

        if (clipCheck && InClip(cx, y))
            continue

        lx := Round(cx) - winX

        if (lx < 0 || lx > winW - CharW)
            continue

        g := PropGlyph(ch, kind)

        DllCall(
            "msimg32\AlphaBlend",
            "Ptr", FrameDC,
            "Int", lx,
            "Int", ly,
            "Int", CellW,
            "Int", CellH,
            "Ptr", g.dc,
            "Int", 0,
            "Int", 0,
            "Int", CellW,
            "Int", CellH,
            "UInt", 0x01FF0000
        )
    }
}

DrawUmbRow(idxList, x, y, winX, winY, winW, winH) {
    global FrameDC, UmbGlyphs, CharW, CharH, CellW, CellH

    ly := Round(y) - winY
    if (ly < 0 || ly > winH - CharH)
        return

    for i, gIdx in idxList {
        if (gIdx = 0)
            continue

        cx := x + (i - 1) * CharW

        if (InClip(cx, y))
            continue

        lx := Round(cx) - winX
        if (lx < 0 || lx > winW - CharW)
            continue

        DllCall(
            "BitBlt",
            "Ptr", FrameDC,
            "Int", lx,
            "Int", ly,
            "Int", CellW,
            "Int", CellH,
            "Ptr", UmbGlyphs[gIdx].dc,
            "Int", 0,
            "Int", 0,
            "UInt", 0x00CC0020
        )
    }
}

DrawUmbrella(winX, winY, winW, winH) {

    global Beh, CharW, CharH, CellW, CellH
    global FrameDC, UmbPoleGlyph

    if (Beh.umb <= 0.03)
        return

    n := Beh.umbN
    mid := (n + 1) / 2

    row1 := []
    row2 := []
    row3 := []

    Loop n {
        distFromCenter := Abs(A_Index - mid) / mid
        isLeft := (A_Index <= mid)

        if (distFromCenter < 0.45)
            row1.Push(isLeft ? 1 : 2)
        else
            row1.Push(0)

        if (distFromCenter < 0.82)
            row2.Push(isLeft ? 2 : 3)
        else
            row2.Push(0)

        row3.Push((distFromCenter < 0.35) ? 3 : (isLeft ? 4 : 5))
    }

    ; Canopy: locked to the text grid
    DrawUmbRow(row1, Beh.cvL, Beh.cvT, winX, winY, winW, winH)
    DrawUmbRow(row2, Beh.cvL, Beh.cvT + CharH, winX, winY, winW, winH)
    DrawUmbRow(row3, Beh.cvL, Beh.cvT + 2 * CharH, winX, winY, winW, winH)

    ; Pole: unlocked so it stays attached to the limb
    poleTopY := Beh.cvT + 3 * CharH
    poleBotY := Beh.hY
    px := Beh.hX - (CharW / 2)
    lx := Round(px) - winX

    if (lx >= 0 && lx <= winW - CharW) {
        currY := poleTopY
        while (currY <= poleBotY) {
            if (!InClip(px, currY)) {
                ly := Round(currY) - winY
                if (ly >= 0 && ly <= winH - CharH) {
                    DllCall(
                        "BitBlt",
                        "Ptr", FrameDC,
                        "Int", lx,
                        "Int", ly,
                        "Int", CellW,
                        "Int", CellH,
                        "Ptr", UmbPoleGlyph.dc,
                        "Int", 0,
                        "Int", 0,
                        "UInt", 0x00CC0020
                    )
                }
            }
            currY += CharH
        }
    }
}

; One random, connected, gently jagged bolt (plus a fork or two) as cell offsets.
GenBolt() {
    rows := 22
    main := []
    off := 0
    dir := (Random(0, 1) = 0) ? -1 : 1

    Loop rows {
        main.Push(off)

        if (Random(1, 100) <= 25)
            dir := -dir

        step := (Random(1, 100) <= 55) ? dir : 0

        if (Abs(off) >= 2)
            step := (off > 0) ? -1 : 1

        off += step
    }

    forks := []
    row := Random(4, 7)

    while (row < rows - 6) {
        o := main[row]
        fo := [o]
        fdir := (Random(0, 1) = 0) ? -1 : 1

        Loop Random(2, 4) {
            o += (Random(1, 100) <= 75) ? fdir : 0
            fo.Push(o)
        }

        forks.Push({row: row, o: fo})
        row += Random(8, 11)
    }

    return {main: main, forks: forks}
}

BoltGlyph(dx) => (dx > 0) ? "\" : (dx < 0) ? "/" : "|"

; Light-weight cell: one core blit, plus two glow blits only when asked.
DrawBoltCell(g, x, y, glow, winX, winY, winW, winH) {
    if (glow) {
        DrawStr(g, x - 2, y, 11, winX, winY, winW, winH)
        DrawStr(g, x + 2, y, 11, winX, winY, winW, winH)
    }
    DrawStr(g, x, y, 10, winX, winY, winW, winH)
}

DrawLightningBolt(winX, winY, winW, winH) {
    global Beh, CharW, CharH, BoundBottom

    bolt := Beh.bolt
    if (!IsObject(bolt))
        return

    dur := Max(1, Beh.lightningUntil - Beh.lightningStart)
    ph := (A_TickCount - Beh.lightningStart) / dur

    x := Beh.lightningX
    y := Beh.lightningY

    bottomY := Beh.shelterOn ? Beh.shelterT : BoundBottom
    if (bottomY <= y)
        return

    main := bolt.main
    rows := main.Length
    lastRow := Min(rows, Ceil((bottomY - y) / CharH))

    ; Animation:
    ;   0.00-0.28  bolt shoots down from the sky
    ;   0.28-0.40  full bolt
    ;   0.40-0.48  quick dark flicker
    ;   0.48-0.72  re-strike, full bolt
    ;   0.72-1.00  glow dies and the bolt fades away from the top down
    headRow := lastRow
    tailRow := 1
    glow := true

    if (ph < 0.28)
        headRow := Max(1, Ceil(lastRow * (ph / 0.28)))
    else if (ph >= 0.40 && ph < 0.48)
        return
    else if (ph >= 0.72) {
        glow := false
        tailRow := 1 + Floor(lastRow * ((ph - 0.72) / 0.28))
    }

    ; only draw rows that fall inside the render window
    row := Max(tailRow, Floor((winY - y) / CharH), 1)

    while (row <= headRow) {
        sy := y + (row - 1) * CharH
        if (sy > winY + winH)
            break

        dx := (row < rows) ? main[row + 1] - main[row] : 0
        DrawBoltCell(BoltGlyph(dx), x + main[row] * CharW, sy, glow, winX, winY, winW, winH)
        row += 1
    }

    ; forks (core only), appear once the bolt has passed their start row
    for f in bolt.forks {
        if (f.row > headRow || f.row < tailRow)
            continue

        fo := f.o
        j := 1
        while (j < fo.Length) {
            fr := f.row + j
            if (fr > headRow)
                break

            sy := y + (fr - 1) * CharH
            if (sy >= winY && sy <= winY + winH)
                DrawStr(BoltGlyph(fo[j + 1] - fo[j]), x + fo[j + 1] * CharW, sy, 10, winX, winY, winW, winH)
            j += 1
        }
    }

    ; tiny impact spark once it has reached the ground / window top
    if (lastRow < rows && headRow = lastRow && ph < 0.72) {
        ix := x + main[lastRow] * CharW
        iy := y + lastRow * CharH
        DrawStr("*", ix - CharW, iy - 2, 10, winX, winY, winW, winH)
        DrawStr("*", ix + CharW, iy - 2, 10, winX, winY, winW, winH)
    }
}

; ==============================================================================
; MUSIC LISTENING  (headphones + head bob)
;
; How "is he listening to music" is decided, for ANY app or website:
;   1. Windows Core Audio: the default output device has a level meter. If it is
;      moving, something is making sound.
;   2. Core Audio also lists every app that has an active audio session. We turn
;      the session's process id into an exe name (spotify.exe, chrome.exe ...).
;   3. Known music apps count as music straight away. For browsers we look at the
;      window titles (Spotify, YouTube Music, SoundCloud, "Artist - Song (Official
;      Audio)" on YouTube ...). Set MusicBrowserAnyAudio := true to skip this check.
; The beat is guessed from jumps in the same level meter; if none is found he
; keeps a steady bob at the last known tempo.
; ==============================================================================

GuidBuf(str) {
    b := Buffer(16, 0)
    DllCall("ole32\CLSIDFromString", "WStr", str, "Ptr", b)
    return b
}

MusicInitAudio() {

    global Music

    Music.meter := 0
    Music.mgr := 0

    try {
        enumr := ComObject("{BCDE0395-E52F-467C-8E3D-C4579291692E}", "{A95664D2-9614-4F35-A746-DE8DB63617E6}")

        dp := 0
        ComCall(4, enumr, "UInt", 0, "UInt", 1, "Ptr*", &dp)      ; eRender, eMultimedia
        dev := ComValue(13, dp)

        mp := 0
        ComCall(3, dev, "Ptr", GuidBuf("{C02216F6-8C67-4B5B-9D00-D008E73E0064}"), "UInt", 23, "Ptr", 0, "Ptr*", &mp)
        Music.meter := ComValue(13, mp)

        gp := 0
        ComCall(3, dev, "Ptr", GuidBuf("{77AA99A0-1BD6-484F-8BC7-2C654C9A9B6F}"), "UInt", 23, "Ptr", 0, "Ptr*", &gp)
        Music.mgr := ComValue(13, gp)
    }
}

MusicPeak() {

    global Music

    if (!IsObject(Music.meter))
        return 0.0

    try {
        pk := 0.0
        ComCall(3, Music.meter, "Float*", &pk)
        return pk
    } catch {
        Music.meter := 0
        Music.mgr := 0
        Music.nextInit := 0       ; device probably changed: reconnect next frame
    }

    return 0.0
}

; Asks the Python backend whether a YouTube tab is in YouTube's "Music" category.
; Returns "music", "other" or "unknown" (not looked up yet, no API key, backend down).
; The backend answers instantly and looks the video up in the background.
YtMusicCategory(title) {

    global BackendReady, YtMusicCache, YtMusicNextTry

    t := RegExReplace(title, "^\(\d+\)\s*")
    t := RegExReplace(t, "i)\s+-\s+YouTube\b.*$")

    if (t = "")
        return "unknown"

    if (YtMusicCache.Has(t))
        return YtMusicCache[t]

    if (!BackendReady || A_TickCount < YtMusicNextTry)
        return "unknown"

    YtMusicNextTry := A_TickCount + 3000

    reply := ""

    try {
        whr := ComObject("WinHttp.WinHttpRequest.5.1")
        whr.SetTimeouts(300, 300, 800, 800)
        whr.Open("POST", "http://127.0.0.1:8765", false)
        whr.SetRequestHeader("Content-Type", "text/plain; charset=utf-8")
        whr.Send("__YTMUSIC__:" title)

        if (whr.Status = 200)
            reply := StrLower(Trim(whr.ResponseText))
    }

    if (reply = "music" || reply = "other") {
        YtMusicCache[t] := reply
        return reply
    }

    return "unknown"
}

; Asks the Python backend which Windows media session (Spotify, Apple Music, Tidal,
; YouTube Music in a browser ...) is playing, and whether it says it is music or video.
; Returns a Map(kind, app, title, artist), or "" when nothing is playing / the backend
; has no media-session support (pip install winsdk). Throttled; answered from a cache.
MediaSessionInfo() {

    global BackendReady, MediaNextTry, MediaLast

    if (A_TickCount < MediaNextTry)
        return MediaLast

    MediaNextTry := A_TickCount + 1200
    MediaLast := ""

    if (!BackendReady)
        return ""

    reply := ""

    try {
        whr := ComObject("WinHttp.WinHttpRequest.5.1")
        whr.SetTimeouts(300, 300, 800, 800)
        whr.Open("POST", "http://127.0.0.1:8765", false)
        whr.SetRequestHeader("Content-Type", "text/plain; charset=utf-8")
        whr.Send("__MEDIA__")

        if (whr.Status = 200)
            reply := whr.ResponseText
    }

    parts := StrSplit(reply, "`t")

    if (parts.Length >= 3 && parts[1] = "playing")
        MediaLast := Map("kind", parts[2], "app", parts[3]
            , "title", (parts.Length >= 4 ? parts[4] : ""), "artist", (parts.Length >= 5 ? parts[5] : ""))

    return MediaLast
}

MusicBrowserTitleIsMusic(exe) {

    ; Only the ACTIVE tab's title is visible, so music in a background tab can't be
    ; read. Rule: browser audio counts as music unless a visible title says it is
    ; something else (a non-music YouTube video, Netflix, Twitch, a call ...).
    nonMusicTitle := "i)tutorial|how to|gameplay|walkthrough|let'?s play|review|reaction|podcast|interview|news|trailer|vlog|lecture|course|explained|documentary|unboxing|highlights|speedrun|stream|episode|season|\bvs\.?\b|\bnba\b|\bnfl\b|\bfifa\b|minecraft|fortnite|gta"
    nonMusicSite := "i)netflix|twitch|prime video|disney\+|hulu|max\.com|crunchyroll|\bzoom\b|google meet|microsoft teams|\bmeet\b|vimeo|dailymotion|kick\.com"

    blocked := false

    for hwnd in WinGetList("ahk_exe " exe) {

        t := WinGetTitle(hwnd)

        if (t = "")
            continue

        if (RegExMatch(t, "i)spotify|youtube music|soundcloud|deezer|tidal|bandcamp|apple music|pandora|amazon music|mixcloud|audiomack|last\.fm|qobuz|napster|jiosaavn|gaana|anghami"))
            return true

        if (RegExMatch(t, "i) - YouTube\b")) {

            ; YouTube's own category is the reliable answer when the backend has it
            cat := YtMusicCategory(t)

            if (cat = "music")
                return true

            if (cat = "other") {
                blocked := true
                continue
            }

            ; not known (yet): fall back to guessing from the title
            if (!RegExMatch(t, nonMusicTitle))
                return true

            blocked := true
        }
        else if (RegExMatch(t, nonMusicSite))
            blocked := true
    }

    return !blocked
}

; True when an app that currently has an active audio session looks like music.
MusicScanLooksLikeMusic() {

    global Music, MusicBrowserAnyAudio

    musicApps := "|spotify.exe|applemusic.exe|itunes.exe|tidal.exe|deezer.exe|amazon music.exe|foobar2000.exe|musicbee.exe|aimp.exe|winamp.exe|wmplayer.exe|music.ui.exe|microsoft.media.player.exe|youtube music.exe|plexamp.exe|amazonmusic.exe|ytmdesktop.exe|youtube music desktop app.exe|pulsar.exe|strawberry.exe|clementine.exe|audacious.exe|mediamonkey.exe|cloudmusic.exe|qqmusic.exe|yandexmusic.exe|"
    browsers := "|chrome.exe|msedge.exe|firefox.exe|brave.exe|opera.exe|vivaldi.exe|arc.exe|"

    ; Windows media sessions: any player that reports "music" (Spotify, Apple Music, Tidal,
    ; YouTube Music, an unlisted app ...) counts, whether or not its exe is in the list below.
    sm := MediaSessionInfo()
    if (IsObject(sm) && sm["kind"] = "music")
        return true

    if (!IsObject(Music.mgr))
        return false

    names := Map()

    try {
        ep := 0
        ComCall(5, Music.mgr, "Ptr*", &ep)
        sessEnum := ComValue(13, ep)

        cnt := 0
        ComCall(3, sessEnum, "Int*", &cnt)

        i := 0
        while (i < cnt) {

            cp := 0
            ComCall(4, sessEnum, "Int", i, "Ptr*", &cp)
            ctl := ComValue(13, cp)
            i += 1

            st := 0
            ComCall(3, ctl, "Int*", &st)

            if (st != 1)                      ; 1 = active
                continue

            ctl2 := ComObjQuery(ctl, "{BFB7FF88-7239-4FC9-8FA2-07C950BE9C6D}")

            pid := 0
            ComCall(14, ctl2, "UInt*", &pid)

            if (pid = 0)                      ; system sounds
                continue

            try names[StrLower(ProcessGetName(pid))] := true
        }
    } catch {
        Music.nextInit := 0
        return false
    }

    for name, _ in names {

        if (InStr(musicApps, "|" name "|"))
            return true

        if (InStr(browsers, "|" name "|") && (MusicBrowserAnyAudio || MusicBrowserTitleIsMusic(name)))
            return true
    }

    return false
}

MusicUpdate(now) {

    global Music, Beh, MusicEnabled

    if (!MusicEnabled) {
        Music.on := false
        return
    }

    if (now >= Music.nextInit) {
        Music.nextInit := now + 20000          ; also picks up a changed default device
        MusicInitAudio()
    }

    pk := MusicPeak()

    if (pk > 0.003)
        Music.audibleUntil := now + 2500

    ; every 1.5 s: is the audible sound actually music?
    if (now >= Music.nextScan) {

        Music.nextScan := now + 1500

        if (now < Music.audibleUntil && MusicScanLooksLikeMusic()) {
            Music.hits += 1
            Music.lastSeen := now
        } else
            Music.hits := 0
    }

    if (!Music.on && Music.hits >= 2)
        Music.on := true
    else if (Music.on && now - Music.lastSeen > 5000) {
        Music.on := false
        Music.hits := 0
    }

    if (!Music.on) {
        Music.prev := pk
        return
    }

    ; beat: a sudden jump above the recent average level
    Music.avg := Music.avg * 0.93 + pk * 0.07

    onset := (pk > 0.012 && pk > Music.avg * 1.5 + 0.004 && pk > Music.prev * 1.15 && now - Music.lastBeat > 280)

    if (onset) {
        dt := now - Music.lastBeat

        if (dt >= 380 && dt <= 900)
            Beh.beatMs := Clamp(Beh.beatMs * 0.8 + dt * 0.2, 380.0, 760.0)

        Music.lastBeat := now
        MusicBob()
    }
    else if (now - Beh.lastBob > Beh.beatMs * 1.35)     ; no beat found: keep the tempo
        MusicBob()

    Music.prev := pk
}

; One head bob: kick the squash/stretch spring so he dips and bounces back.
MusicBob() {

    global Beh, Music, CenterX, CenterY, BodyRadius

    Beh.lastBob := A_TickCount

    if (Beh.mode != "" || Beh.hopping || Beh.hp < 0.6)
        return

    Beh.svy -= 0.085
    Beh.svx += 0.035

    ; every other bob, a little note floats off
    Music.noteSide := -Music.noteSide

    if (Music.noteSide > 0)
        AddPart(CenterX + BodyRadius * 0.95, CenterY - BodyRadius * 0.55, 0.30, -0.55, 0, 60, (Random(0, 1) ? "~" : "*"), Random(6, 7))
    else
        AddPart(CenterX - BodyRadius * 0.95, CenterY - BodyRadius * 0.55, -0.30, -0.55, 0, 60, (Random(0, 1) ? "~" : "*"), Random(6, 7))
}

; Headphones: a band arcing over the head and a cup on each side. They follow the
; body's squash, and slide down from above (with a bounce) when put on.
DrawHeadphones(winX, winY, winW, winH) {

    global Beh, CenterX, CenterY, BodyRadius, CharW, CharH

    hp := Beh.hp

    if (hp <= 0.03)
        return

    a := BodyRadius * Beh.sx + 3
    b := BodyRadius * Beh.sy + 3

    cy := CenterY - (1.0 - Min(hp, 1.0)) * (b + 70)

    n := Max(8, Round(3.14159 * Sqrt((a * a + b * b) / 2) * 0.84 / CharW))

    i := 0
    while (i < n) {

        th := (168 - i * (156 / (n - 1))) * 0.0174533

        px := CenterX + a * Cos(th)
        py := cy - b * Sin(th)

        dx := Abs(a * Sin(th))
        dy := b * Cos(th)
        ay := Abs(dy)

        if (ay < 0.38 * dx)
            ch := "-"
        else if (dx < 0.38 * ay)
            ch := "|"
        else
            ch := (dy < 0) ? "/" : "\"

        DrawStr(ch, px - CharW / 2, py - CharH / 2, 12, winX, winY, winW, winH)
        i += 1
    }

    cupY := cy - b * 0.10 - 1.5 * CharH

    Loop 2 {
        DrawStr("#|", CenterX - a - CharW, cupY + A_Index * CharH, 13, winX, winY, winW, winH)
        DrawStr("|#", CenterX + a - CharW, cupY + A_Index * CharH, 13, winX, winY, winW, winH)
    }
}

Spaces(n) {
    out := ""
    Loop Max(0, n)
        out .= " "
    return out
}

CenterStr(str, w) {
    l := (w - StrLen(str)) // 2
    return Spaces(l) str Spaces(w - StrLen(str) - l)
}

; A little ASCII card under him (or above, near the screen bottom) showing the
; live time. It unrolls left to right, the colon blinks, and it rolls back up.
DrawClockCard(winX, winY, winW, winH) {

    global Beh, CenterX, CenterY, BodyRadius, CharW, CharH
    global WorkLeft, WorkRight, WorkBottom

    now := A_TickCount
    t := now - Beh.clockStart
    remaining := Beh.clockUntil - now

    W := 16
    cols := W

    if (t < 260)
        cols := Ceil(W * t / 260)
    else if (remaining < 260)
        cols := Ceil(W * remaining / 260)

    if (cols <= 0)
        return

    timeStr := FormatTime(, "HH:mm:ss")
    if (Mod(now // 500, 2) = 1)
        timeStr := StrReplace(timeStr, ":", " ")

    dateStr := StrUpper(FormatTime(, "ddd d MMM"))

    dashes := StrReplace(Spaces(W - 2), " ", "-")
    edge := "|" Spaces(W - 2) "|"

    cardW := W * CharW
    cardH := 4 * CharH
    x := Round(Max(WorkLeft, Min(WorkRight - cardW, CenterX - cardW / 2)))
    y := Round(CenterY + BodyRadius + 22)

    if (y + cardH > WorkBottom)
        y := Round(CenterY - BodyRadius - 22 - cardH)

    ; Same glyphs as the dialogue panel (Consolas on the palette's dark background).
    ; Text kinds: 2 = soft (frame), 3 = dim (date), 5 = accent (time).
    inner := W - 2

    DrawPanelStr(SubStr("." dashes ".", 1, cols), x, y, 2, winX, winY, winW, winH)
    DrawPanelStr(SubStr("'" dashes "'", 1, cols), x, y + 3 * CharH, 2, winX, winY, winW, winH)

    rowTime := y + CharH
    rowDate := y + 2 * CharH

    DrawPanelStr("|", x, rowTime, 2, winX, winY, winW, winH)
    DrawPanelStr("|", x, rowDate, 2, winX, winY, winW, winH)

    if (cols > 1) {
        DrawPanelStr(SubStr(CenterStr(timeStr, inner), 1, cols - 1), x + CharW, rowTime, 5, winX, winY, winW, winH)
        DrawPanelStr(SubStr(CenterStr(dateStr, inner), 1, cols - 1), x + CharW, rowDate, 3, winX, winY, winW, winH)
    }

    if (cols >= W) {
        DrawPanelStr("|", x + (W - 1) * CharW, rowTime, 2, winX, winY, winW, winH)
        DrawPanelStr("|", x + (W - 1) * CharW, rowDate, 2, winX, winY, winW, winH)
    }
}

; Draws text with the dialogue panel's glyphs (opaque cells, spaces included).
DrawPanelStr(str, x, y, kind, winX, winY, winW, winH) {

    global FrameDC, CharW, CharH, CellW, CellH

    ly := Round(y) - winY

    if (ly < 0 || ly > winH - CharH)
        return

    Loop Parse, str {

        lx := Round(x + (A_Index - 1) * CharW) - winX

        if (lx < 0 || lx > winW - CharW)
            continue

        DllCall(
            "BitBlt",
            "Ptr", FrameDC,
            "Int", lx,
            "Int", ly,
            "Int", CellW,
            "Int", CellH,
            "Ptr", GetTextGlyph(A_LoopField, kind).dc,
            "Int", 0,
            "Int", 0,
            "UInt", 0x00CC0020
        )
    }
}

DrawProps(winX, winY, winW, winH) {

    global Beh, Parts, CenterX, CenterY, BodyRadius

    DrawHeadphones(winX, winY, winW, winH)

    ; Foreground particles (rain, splashes, hearts, zzz, dust)
    for p in Parts
        DrawStr(p.txt, p.x, p.y, p.kind, winX, winY, winW, winH, p.rain)

    if (A_TickCount < Beh.clockUntil)
        DrawClockCard(winX, winY, winW, winH)

    ; Speech bubble
    if (Beh.bubble != "")
        DrawStr(Beh.bubble, CenterX + BodyRadius + 6, CenterY - BodyRadius * 0.9, Beh.bubbleKind, winX, winY, winW, winH)
}