// Unbrick Boost: makes a Mac's own speakers louder, up to 125%, without crackling. macOS 14.2 and later.
//
// It puts nothing into the system: no driver, no restart, no admin password. macOS hands it the sound the other apps
// are playing (a "process tap"), the limiter in limiter.h makes it louder, and it plays the result on the speakers.
// If this app stops for any reason, macOS plays the sound normally again by itself.
//
// Sound is never recorded, saved or sent: it lives in memory for 5 thousandths of a second. There is no network code.
// It works only on the Mac's own speakers. Headphones, Bluetooth, screens and TVs are left alone: too loud there hurts hearing.
//
//   UnbrickBoost              the menu bar app
//   UnbrickBoost --check      says what it would do, changes nothing
//   UnbrickBoost --log        the app, also printing its status when it changes (for testing)
#import <Cocoa/Cocoa.h>
#import <CoreAudio/CoreAudio.h>
#import <CoreAudio/AudioHardwareTapping.h>
#import <CoreAudio/CATapDescription.h>
#include <stdatomic.h>
#include "limiter.h"

static BOOL logging;
static AudioObjectPropertyAddress addr(AudioObjectPropertySelector s, AudioObjectPropertyScope scope) {
    return (AudioObjectPropertyAddress){ s, scope, kAudioObjectPropertyElementMain };
}
static UInt32 getU32(AudioObjectID o, AudioObjectPropertySelector s, AudioObjectPropertyScope scope, BOOL *found) {
    AudioObjectPropertyAddress a = addr(s, scope); UInt32 v = 0, n = sizeof v;
    BOOL ok = AudioObjectHasProperty(o, &a) && AudioObjectGetPropertyData(o, &a, 0, NULL, &n, &v) == noErr;
    if (found) *found = ok;
    return ok ? v : 0;
}
static NSString *getStr(AudioObjectID o, AudioObjectPropertySelector s) {
    AudioObjectPropertyAddress a = addr(s, kAudioObjectPropertyScopeGlobal); CFStringRef v = NULL; UInt32 n = sizeof v;
    return AudioObjectGetPropertyData(o, &a, 0, NULL, &n, &v) == noErr && v ? CFBridgingRelease(v) : nil;
}
static AudioObjectID outputDevice(void) { return getU32(kAudioObjectSystemObject, kAudioHardwarePropertyDefaultOutputDevice, kAudioObjectPropertyScopeGlobal, NULL); }

// The Mac's own speakers and nothing else. On Macs where the headphone socket shares the device, the "data source" says which is in use.
static BOOL isOwnSpeakers(AudioObjectID d) {
    if (!d || getU32(d, kAudioDevicePropertyTransportType, kAudioObjectPropertyScopeGlobal, NULL) != kAudioDeviceTransportTypeBuiltIn) return NO;
    BOOL has; UInt32 src = getU32(d, kAudioDevicePropertyDataSource, kAudioObjectPropertyScopeOutput, &has);
    if (has) return src == 'ispk';
    if ([getStr(d, kAudioDevicePropertyDeviceUID) isEqualToString:@"BuiltInSpeakerDevice"]) return YES;      // the name below is translated on Macs not set to English
    return [getStr(d, kAudioObjectPropertyName) rangeOfString:@"speaker" options:NSCaseInsensitiveSearch].length > 0;
}

// ---------------- the audio thread ----------------
typedef struct {
    ub_limiter lim; _Atomic float target; atomic_bool heard, play; atomic_uint quiet; UInt32 left, right;   // quiet = samples of silence in a row
} engine;

static OSStatus render(AudioObjectID dev, const AudioTimeStamp *now, const AudioBufferList *in, const AudioTimeStamp *it,
                       AudioBufferList *out, const AudioTimeStamp *ot, void *ctx) {
    engine *e = ctx;
    for (UInt32 b = 0; b < out->mNumberBuffers; b++) memset(out->mBuffers[b].mData, 0, out->mBuffers[b].mDataByteSize);
    if (!in || !in->mNumberBuffers || !out->mNumberBuffers) return noErr;
    const AudioBuffer *src = &in->mBuffers[in->mNumberBuffers - 1];          // the tap comes after any microphones
    if (!src->mData || !src->mNumberChannels) return noErr;
    const float *x = src->mData; UInt32 ic = src->mNumberChannels, frames = src->mDataByteSize / (ic * sizeof(float));
    float *dst[2] = { NULL, NULL }; UInt32 step[2] = { 0, 0 }, ch = 0, want[2] = { e->left, e->right };
    for (UInt32 b = 0; b < out->mNumberBuffers; b++) {
        AudioBuffer *o = &out->mBuffers[b]; if (!o->mNumberChannels) continue;
        UInt32 room = o->mDataByteSize / (o->mNumberChannels * sizeof(float)); if (room < frames) frames = room;
        for (int c = 0; c < 2; c++) if (want[c] >= ch && want[c] < ch + o->mNumberChannels) { dst[c] = (float *)o->mData + (want[c] - ch); step[c] = o->mNumberChannels; }
        ch += o->mNumberChannels;
    }
    float target = atomic_load_explicit(&e->target, memory_order_relaxed), loud = 0; BOOL play = atomic_load(&e->play);
    for (UInt32 i = 0; i < frames; i++) {
        float s[2] = { x[i * ic], x[i * ic + (ic > 1)] }, y[2];
        loud = fmaxf(loud, fmaxf(fabsf(s[0]), fabsf(s[1])));
        if (!play) continue;
        ub_step(&e->lim, target, s, y);
        if (dst[0] && dst[0] == dst[1]) dst[0][i * step[0]] = (y[0] + y[1]) / 2;
        else for (int c = 0; c < 2; c++) if (dst[c]) dst[c][i * step[c]] = y[c];
    }
    if (loud > 0) { atomic_store(&e->heard, true); atomic_store(&e->quiet, 0); } else atomic_fetch_add(&e->quiet, frames);
    return noErr;
}

// ---------------- the app ----------------
@interface Boost : NSObject <NSApplicationDelegate>
@end
@implementation Boost {
    engine e; AudioObjectID tap, agg, speakers, watched; AudioDeviceIOProcID proc; double rate;
    BOOL on, allowed; NSDate *restUntil; NSString *status;
    NSStatusItem *item; NSMenuItem *toggle, *info; NSSlider *slider;
}

- (NSString *)start {   // nil = running
    speakers = outputDevice(); NSString *uid = getStr(speakers, kAudioDevicePropertyDeviceUID);
    AudioObjectPropertyAddress a = addr(kAudioHardwarePropertyTranslatePIDToProcessObject, kAudioObjectPropertyScopeGlobal);
    pid_t pid = getpid(); AudioObjectID me = kAudioObjectUnknown; UInt32 n = sizeof me;
    AudioObjectGetPropertyData(kAudioObjectSystemObject, &a, sizeof pid, &pid, &n, &me);
    if (!uid || me == kAudioObjectUnknown) return @"Couldn't reach the sound system";      // without `me` it would hear itself and howl

    // Until real sound has arrived once, it only listens and the Mac plays as normal. If macOS hasn't given permission
    // the tap is pure silence, and taking over then would mute the Mac.
    BOOL play = allowed;
    CATapDescription *d = [[CATapDescription alloc] initStereoGlobalTapButExcludeProcesses:@[ @(me) ]];
    d.name = @"Unbrick Boost"; d.privateTap = YES; d.muteBehavior = play ? CATapMutedWhenTapped : CATapUnmuted;
    OSStatus err = AudioHardwareCreateProcessTap(d, &tap);
    if (err) { tap = 0; return [NSString stringWithFormat:@"macOS refused (code %d)", (int)err]; }
    NSDictionary *desc = @{
        @kAudioAggregateDeviceNameKey: @"Unbrick Boost", @kAudioAggregateDeviceUIDKey: NSUUID.UUID.UUIDString,
        @kAudioAggregateDeviceMainSubDeviceKey: uid, @kAudioAggregateDeviceIsPrivateKey: @YES, @kAudioAggregateDeviceIsStackedKey: @NO,
        @kAudioAggregateDeviceTapAutoStartKey: @YES, @kAudioAggregateDeviceSubDeviceListKey: @[ @{ @kAudioSubDeviceUIDKey: uid } ],
        @kAudioAggregateDeviceTapListKey: @[ @{ @kAudioSubTapUIDKey: d.UUID.UUIDString, @kAudioSubTapDriftCompensationKey: @YES } ] };
    err = AudioHardwareCreateAggregateDevice((__bridge CFDictionaryRef)desc, &agg);
    if (err) { agg = 0; [self stop]; return [NSString stringWithFormat:@"Couldn't set up the speakers (code %d)", (int)err]; }

    Float64 r = 0; n = sizeof r; a = addr(kAudioDevicePropertyNominalSampleRate, kAudioObjectPropertyScopeGlobal);
    if (AudioObjectGetPropertyData(agg, &a, 0, NULL, &n, &r) || r < 8000 || r > 192000) { [self stop]; return @"The speakers use an unusual sound format"; }
    rate = r; UInt32 lr[2] = { 1, 2 }; n = sizeof lr; a = addr(kAudioDevicePropertyPreferredChannelsForStereo, kAudioObjectPropertyScopeOutput);
    AudioObjectGetPropertyData(speakers, &a, 0, NULL, &n, lr);
    e.left = lr[0] ? lr[0] - 1 : 0; e.right = lr[1] ? lr[1] - 1 : e.left;
    ub_init(&e.lim, r); atomic_store(&e.heard, false); atomic_store(&e.quiet, 0); atomic_store(&e.play, play);
    err = AudioDeviceCreateIOProcID(agg, render, &e, &proc);
    if (!err) err = AudioDeviceStart(agg, proc);
    if (err) { [self stop]; return [NSString stringWithFormat:@"Couldn't start the sound (code %d)", (int)err]; }
    return nil;
}

- (void)stop {   // macOS un-mutes the other apps the moment the tap goes
    if (agg) { if (proc) { AudioDeviceStop(agg, proc); AudioDeviceDestroyIOProcID(agg, proc); proc = NULL; } AudioHardwareDestroyAggregateDevice(agg); agg = 0; }
    if (tap) { AudioHardwareDestroyProcessTap(tap); tap = 0; }
}

- (void)refresh {   // called when anything changes, and twice a second while on
    AudioObjectID dev = outputDevice(); [self watch:dev];
    if (!on) { [self stop]; status = @"Off"; }
    else if (!isOwnSpeakers(dev)) { [self stop]; status = @"Paused: that isn't the Mac's own speakers"; }
    else {
        if (agg && dev != speakers) [self stop];
        if (agg && !allowed && atomic_load(&e.heard)) { allowed = YES; [self stop]; }          // real sound arrived: safe to take over
        else if (agg && atomic_load(&e.quiet) > rate * 60) { [self stop]; restUntil = [NSDate dateWithTimeIntervalSinceNow:2]; }   // a minute of silence: let the Mac sleep
        if (!agg && (!restUntil || restUntil.timeIntervalSinceNow < 0)) {
            BOOL playing = getU32(dev, kAudioDevicePropertyDeviceIsRunningSomewhere, kAudioObjectPropertyScopeGlobal, NULL) != 0;
            NSString *why = playing ? [self start] : nil; if (playing) restUntil = nil;
            if (why) { on = NO; status = why; }
        }
        if (on) status = agg && allowed ? [NSString stringWithFormat:@"Boosting to %d%%", slider.intValue] : agg ? @"Listening for sound…" : @"Ready: starts when something plays";
    }
    if (logging && ![info.title isEqual:status]) { printf("%s\n", status.UTF8String); fflush(stdout); }
    toggle.state = on ? NSControlStateValueOn : NSControlStateValueOff; info.title = status;
    item.button.image = [NSImage imageWithSystemSymbolName:on && agg && allowed ? @"speaker.wave.3.fill" : @"speaker.wave.1" accessibilityDescription:@"Unbrick Boost"];
}

- (void)watch:(AudioObjectID)dev {   // react at once when headphones go in
    if (dev == watched) return;
    AudioObjectPropertyAddress src = addr(kAudioDevicePropertyDataSource, kAudioObjectPropertyScopeOutput);
    if (watched) AudioObjectRemovePropertyListener(watched, &src, changed, (__bridge void *)self);
    watched = dev; if (dev) AudioObjectAddPropertyListener(dev, &src, changed, (__bridge void *)self);
}
static OSStatus changed(AudioObjectID o, UInt32 n, const AudioObjectPropertyAddress *a, void *me) {
    Boost *b = (__bridge Boost *)me; dispatch_async(dispatch_get_main_queue(), ^{ [b refresh]; }); return noErr;
}

- (void)flip { on = !on; restUntil = nil; [NSUserDefaults.standardUserDefaults setBool:on forKey:@"on"]; [self refresh]; }
- (void)slide { float v = slider.floatValue / 100; atomic_store(&e.target, v * v * v); [NSUserDefaults.standardUserDefaults setFloat:slider.floatValue forKey:@"percent"]; [self refresh]; }
- (void)privacy { [NSWorkspace.sharedWorkspace openURL:[NSURL URLWithString:@"x-apple.systempreferences:com.apple.preference.security?Privacy_ScreenCapture"]]; }

- (void)applicationDidFinishLaunching:(NSNotification *)n {
    NSUserDefaults *u = NSUserDefaults.standardUserDefaults; [u registerDefaults:@{ @"on": @YES, @"percent": @125 }]; on = [u boolForKey:@"on"];
    item = [NSStatusBar.systemStatusBar statusItemWithLength:NSVariableStatusItemLength]; NSMenu *m = [NSMenu new]; m.autoenablesItems = NO;
    toggle = [m addItemWithTitle:@"Louder speakers" action:@selector(flip) keyEquivalent:@""]; toggle.target = self;
    slider = [NSSlider sliderWithValue:fminf(125, fmaxf(100, [u floatForKey:@"percent"])) minValue:100 maxValue:125 target:self action:@selector(slide)];
    slider.frame = NSMakeRect(20, 4, 180, 22); slider.accessibilityLabel = @"Boost";
    NSView *v = [[NSView alloc] initWithFrame:NSMakeRect(0, 0, 220, 30)]; [v addSubview:slider]; NSMenuItem *s = [NSMenuItem new]; s.view = v; [m addItem:s];
    info = [m addItemWithTitle:@"" action:nil keyEquivalent:@""]; info.enabled = NO;
    [m addItemWithTitle:@"Loud for hours wears speakers out. Buzzing? Turn it down." action:nil keyEquivalent:@""].enabled = NO; [m addItem:NSMenuItem.separatorItem];
    [m addItemWithTitle:@"No difference? Allow it in Privacy settings…" action:@selector(privacy) keyEquivalent:@""].target = self;
    [m addItemWithTitle:@"Quit (sound goes back to normal)" action:@selector(terminate:) keyEquivalent:@"q"].target = NSApp;
    item.menu = m;
    AudioObjectPropertyAddress out = addr(kAudioHardwarePropertyDefaultOutputDevice, kAudioObjectPropertyScopeGlobal);
    AudioObjectAddPropertyListener(kAudioObjectSystemObject, &out, changed, (__bridge void *)self);
    NSTimer *t = [NSTimer timerWithTimeInterval:0.5 target:self selector:@selector(refresh) userInfo:nil repeats:YES]; t.tolerance = 0.2;
    [NSRunLoop.mainRunLoop addTimer:t forMode:NSRunLoopCommonModes];
    [self slide];
}
- (void)applicationWillTerminate:(NSNotification *)n { [self stop]; }
@end

int main(int argc, char **argv) {
    @autoreleasepool {
        if (argc > 1 && !strcmp(argv[1], "--check")) {
            AudioObjectID d = outputDevice(); BOOL own = isOwnSpeakers(d);
            printf("%s\n", [NSString stringWithFormat:@"Sound goes to: %@. %@", getStr(d, kAudioObjectPropertyName) ?: @"nothing", own ? @"These are the Mac's own speakers, so they can be boosted." : @"Not the Mac's own speakers, so nothing would be boosted."].UTF8String);
            return own ? 0 : 1;
        }
        logging = argc > 1 && !strcmp(argv[1], "--log");
        NSApplication *app = NSApplication.sharedApplication; [app setActivationPolicy:NSApplicationActivationPolicyAccessory];
        static Boost *b; b = [Boost new]; app.delegate = b; [app run];
    }
    return 0;
}
