import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import '../models/wiz_bulb.dart';
import '../services/screen_capture_service.dart';
import '../services/settings_service.dart';
import '../services/sync_service.dart';
import '../services/wiz_bulb_service.dart';
import '../widgets/focus_ring.dart';
import '../widgets/lamp_area_menu.dart';
import '../widgets/remote_slider.dart';
import '../widgets/wizlight_backdrop.dart';

enum _LampSetupAction { discover, addIp }

class HomeScreen extends StatefulWidget {
  const HomeScreen({super.key, this.bulbService, this.isTelevision = false});

  final bool isTelevision;

  final WizBulbService? bulbService;

  @override
  State<HomeScreen> createState() => _HomeScreenState();
}

class _HomeScreenState extends State<HomeScreen> with WidgetsBindingObserver {
  final SettingsService _settingsService = SettingsService();
  late final WizBulbService _bulbService =
      widget.bulbService ?? WizBulbService();
  late final ScreenCaptureService _captureService;

  List<WizBulb> _bulbs = const <WizBulb>[];
  SyncSettings _settings = const SyncSettings();
  final _runtimeStats = ValueNotifier<SyncRuntimeStats?>(null);
  final _syncActionFocus = FocusNode(debugLabel: 'Sync action');
  final _bodyFocus = FocusNode(
      debugLabel: 'Body', canRequestFocus: false, skipTraversal: true);
  final _headerFocus = <FocusNode>[
    FocusNode(debugLabel: 'Header: Discover'),
    FocusNode(debugLabel: 'Header: Add'),
    FocusNode(debugLabel: 'Header: Help'),
  ];
  static const _diagnosticsDuration = Duration(milliseconds: 200);
  final _diagnosticsBody = GlobalKey();
  Timer? _diagnosticsScroll;
  Timer? _lampHighlightTimer;
  bool _highlightLampActions = false;
  bool _hdrFallbackShown = false;
  bool _playingPending = false;
  bool _pendingAutoRetry = false;
  String? _pendingMediaUri;
  bool _loading = true;
  bool _discovering = false;
  bool _syncRunning = false;
  bool _localVideo = false;
  bool _playerRunning = false;
  String _syncBackend = 'screen'; // 'screen' | 'usb'
  String? _status;
  bool _busy = false;
  bool _restartNeeded = false;
  String? _runningSessionId;
  int _settingsRevision = 0;
  int? _settingsRevisionAtStart;
  int _sentSettingsRevision = 0;
  int _savedSettingsRevision = 0;
  bool _applyingLiveSettings = false;
  bool _savingSettings = false;
  Timer? _settingsSaveTimer;
  String _sessionState = 'stopped';
  String? _lastMediaUri;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    _captureService = ScreenCaptureService()
      ..onStats = (stats) {
        if (mounted) {
          final hdrChanged = (_runtimeStats.value?.hdrCaptureActive ?? false) !=
              stats.hdrCaptureActive;
          _runtimeStats.value = stats;
          if (hdrChanged) setState(() {});
          if (stats.hdrFallback) _noteHdrFallback();
        }
      };
    _captureService.onSession = _onSession;
    _captureService.onPendingMedia = _checkPendingMedia;
    _load();
  }

  Future<void> _load() async {
    final bulbs = await _settingsService.loadBulbs();
    final settings = await _settingsService.loadSyncSettings();
    if (!mounted) {
      return;
    }
    setState(() {
      _bulbs = bulbs;
      _settings = settings;
      _loading = false;
      _status = _settingsService.warning;
    });
    await _refreshSession();
    await _checkPendingMedia();
  }

  Future<bool> _saveBulbs(List<WizBulb> bulbs, {String? turnOffIp}) async {
    if (_transitioning) return false;
    setState(() => _busy = true);
    try {
      final targets = WizBulb.syncTargets(bulbs);
      final previousTargets = WizBulb.syncTargets(_bulbs);
      var stoppedIps = const <String>[];
      if ((_syncRunning || _playerRunning) &&
          WizBulb.encodeList(targets) != WizBulb.encodeList(previousTargets)) {
        if (targets.isEmpty) {
          if (_playerRunning) {
            await _captureService.stopMedia();
          } else {
            await _captureService.stopCapture();
          }
          await _refreshSession();
          stoppedIps = previousTargets.map((bulb) => bulb.ip).toList();
        } else {
          await _captureService.updateTargets(targets);
        }
      }
      await _settingsService.saveBulbs(bulbs);
      if (!mounted) return false;
      final leavingSetup = _tvSetup && bulbs.isNotEmpty;
      setState(() => _bulbs = bulbs.toList(growable: false));
      if (leavingSetup) {
        WidgetsBinding.instance.addPostFrameCallback((_) {
          if (mounted && ModalRoute.of(context)?.isCurrent == true) {
            _focusSyncAction();
          }
        });
      }
      if (turnOffIp != null) {
        final confirmed = await _bulbService.turnOff(turnOffIp);
        if (mounted) {
          setState(() {
            _status = confirmed
                ? 'Bulb turned off'
                : 'Bulb did not confirm power off';
          });
        }
      }
      // The last selected light left the session: switch it off, not freeze it.
      for (final ip in stoppedIps) {
        if (ip == turnOffIp) continue;
        final confirmed = await _bulbService.turnOff(ip);
        if (mounted) {
          setState(() {
            _status = confirmed
                ? 'Bulb turned off'
                : 'Bulb did not confirm power off';
          });
        }
      }
      if (mounted) {
        setState(() => _busy = false);
        _retryPendingSoon();
      }
      return true;
    } catch (error) {
      if (mounted) setState(() => _status = 'Bulb settings: $error');
      return false;
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  void _changeSettings(SyncSettings settings, {bool debounceSave = false}) {
    setState(() {
      _settings = settings;
      if (!settings.brightnessFollow || settings.blackSceneMode == 'hold') {
        _localVideo = false;
      }
      _settingsRevision++;
    });
    unawaited(_applyLiveSettings());
    if (debounceSave) {
      _settingsSaveTimer?.cancel();
      _settingsSaveTimer = Timer(
        const Duration(milliseconds: 300),
        _flushSettingsSave,
      );
    } else {
      unawaited(_flushSettingsSave());
    }
  }

  Future<void> _flushSettingsSave() async {
    _settingsSaveTimer?.cancel();
    _settingsSaveTimer = null;
    if (_savingSettings) return;
    _savingSettings = true;
    try {
      // A newer drag can restart the debounce while a write is in flight.
      while (_settingsSaveTimer == null &&
          _savedSettingsRevision != _settingsRevision) {
        final revision = _settingsRevision;
        try {
          await _settingsService.saveSyncSettings(_settings);
          _savedSettingsRevision = revision;
        } catch (error) {
          if (mounted) {
            setState(() => _status = 'Could not save settings: $error');
          }
          if (revision == _settingsRevision) break;
        }
      }
    } finally {
      _savingSettings = false;
    }
  }

  Future<void> _applyLiveSettings() async {
    if (_applyingLiveSettings) return;
    _applyingLiveSettings = true;
    try {
      var sessionId = _runningSessionId;
      while (sessionId != null && _sentSettingsRevision != _settingsRevision) {
        final revision = _settingsRevision;
        _sentSettingsRevision = revision;
        // Read the latest snapshot only when the preceding update is done.
        try {
          final restart = await _captureService.updateSettings(_settings,
              localVideo: _localVideo);
          if (mounted &&
              sessionId == _runningSessionId &&
              revision == _settingsRevision) {
            if (restart == null) {
              setState(() => _status =
                  'Live update rejected. Stop and start sync to apply these settings.');
              break;
            }
            final needed = restart.isNotEmpty;
            if (needed != _restartNeeded) {
              setState(() => _restartNeeded = needed);
            }
          }
        } catch (error) {
          if (mounted &&
              sessionId == _runningSessionId &&
              revision == _settingsRevision) {
            setState(() => _status = 'Could not apply live settings: $error');
          }
        }
        sessionId = _runningSessionId;
      }
    } finally {
      _applyingLiveSettings = false;
    }
  }

  Future<void> _discover() async {
    if (_discovering || _transitioning) return;
    setState(() {
      _discovering = true;
      _status = 'Discovering bulbs...';
    });
    try {
      final discovered = await _bulbService.discover();
      if (!mounted) {
        return;
      }
      if (discovered.isEmpty) {
        setState(() => _status = 'No bulbs found. Add by IP instead.');
        return;
      }
      if (!await _saveBulbs(WizBulb.merge(_bulbs, discovered))) return;
      if (!mounted) {
        return;
      }
      setState(() => _status = 'Found ${discovered.length} bulb(s)');
    } catch (error) {
      if (!mounted) {
        return;
      }
      setState(() => _status = 'Discovery failed: $error');
    } finally {
      if (mounted) setState(() => _discovering = false);
    }
  }

  Future<void> _addIp() async {
    if (_transitioning || _discovering) return;
    var ip = '';
    var checking = false;
    String? error;
    final lamp = await showDialog<WizBulb>(
      context: context,
      builder: (context) => StatefulBuilder(builder: (context, refresh) {
        Future<void> verify() async {
          if (checking) return;
          if (!WizBulb.isValidIp(ip)) {
            refresh(() => error = 'Enter a valid IPv4 bulb address.');
            return;
          }
          refresh(() {
            checking = true;
            error = null;
          });
          WizBulb? reply;
          try {
            reply = await _bulbService.verifyIp(ip, index: _bulbs.length + 1);
          } on SocketException {
            // Use the same actionable message for a timeout or missing network.
          }
          if (!context.mounted || ModalRoute.of(context)?.isCurrent != true) {
            return;
          }
          if (reply != null) {
            Navigator.pop(context, reply);
          } else {
            refresh(() {
              checking = false;
              error = 'No WiZ reply. Check power, Wi-Fi and the IP address.';
            });
          }
        }

        return AlertDialog(
          title: const Text('Add WiZ Bulb IP'),
          content: TextField(
            readOnly: checking,
            onChanged: (value) => ip = value.trim(),
            onSubmitted: (_) => verify(),
            decoration: InputDecoration(
                hintText: '192.168.1.10', errorText: error, errorMaxLines: 3),
            keyboardType: const TextInputType.numberWithOptions(decimal: true),
            autofocus: true,
          ),
          actions: <Widget>[
            TextButton(
                onPressed: () => Navigator.pop(context),
                child: const Text('Cancel')),
            FilledButton(
                onPressed: verify, child: Text(checking ? 'Checking…' : 'Add')),
          ],
        );
      }),
    );
    if (lamp == null || !mounted) return;
    if (await _saveBulbs(WizBulb.merge(_bulbs, [lamp])) && mounted) {
      setState(() => _status = 'Verified WiZ light at ${lamp.ip}');
    }
  }

  Future<void> _showLampSetup() async {
    _lampHighlightTimer?.cancel();
    setState(() => _highlightLampActions = true);
    _lampHighlightTimer = Timer(const Duration(seconds: 5), () {
      setState(() => _highlightLampActions = false);
    });
    final action = await showDialog<_LampSetupAction>(
      context: context,
      barrierColor: const Color(0x66000000),
      builder: (context) => AlertDialog(
        icon: const Icon(Icons.lightbulb_outline),
        title: const Text('Add your lamps first'),
        content: const Text(
          'Discover finds lamps on your Wi-Fi network. Use + to add a lamp by IP address.',
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(context),
            child: const Text('Close'),
          ),
          OutlinedButton.icon(
            onPressed: () => Navigator.pop(context, _LampSetupAction.addIp),
            icon: const Icon(Icons.add),
            label: const Text('Add by IP'),
          ),
          FilledButton.icon(
            autofocus: true,
            onPressed: () => Navigator.pop(context, _LampSetupAction.discover),
            icon: const Icon(Icons.search),
            label: const Text('Discover'),
          ),
        ],
      ),
    );
    if (!mounted) return;
    switch (action) {
      case _LampSetupAction.discover:
        await _discover();
      case _LampSetupAction.addIp:
        await _addIp();
      case null:
        break;
    }
  }

  void _onSession(Map<dynamic, dynamic> session) {
    if (!mounted) return;
    setState(() {
      _sessionState = session['state'] as String? ?? 'stopped';
      final running = _sessionState == 'running';
      final sessionId =
          running ? (session['sessionId'] as String? ?? '') : null;
      if (_runningSessionId != sessionId) {
        _localVideo = false;
        _restartNeeded = false;
        if (sessionId != null) {
          _sentSettingsRevision = _settingsRevisionAtStart ?? 0;
          _settingsRevisionAtStart = null;
        }
      }
      _runningSessionId = sessionId;
      _syncRunning = running && session['backend'] == 'screen';
      _playerRunning = running && session['backend'] == 'usb';
      if (running) _syncBackend = session['backend'] as String? ?? 'screen';
      _status = session['error'] as String? ?? 'Sync $_sessionState';
      if (_sessionState == 'stopped' || _sessionState == 'error') {
        _settingsRevisionAtStart = null;
        // Stale numbers from the previous run must not look live.
        _runtimeStats.value = null;
      }
    });
    unawaited(_applyLiveSettings());
    if (session['hdrFallback'] == true) _noteHdrFallback();
    _retryPendingSoon();
  }

  void _noteHdrFallback() {
    if (_hdrFallbackShown || !mounted) return;
    _hdrFallbackShown = true;
    ScaffoldMessenger.maybeOf(context)?.showSnackBar(const SnackBar(
        content: Text(
            "HDR capture isn't supported on this device - using standard capture.")));
  }

  /// Collects a video opened from outside the app ("Open with"). The URI is
  /// kept in [_pendingMediaUri] until the player actually accepts it.
  Future<void> _checkPendingMedia() async {
    if (!mounted) return;
    final uri = await _captureService.takePendingMediaUri();
    if (uri != null && mounted) {
      setState(() {
        _pendingMediaUri = uri;
        _syncBackend = 'usb';
      });
    }
    await _playPending();
  }

  String get _pendingMediaName {
    var uri = _pendingMediaUri ?? '';
    try {
      uri = Uri.decodeFull(uri);
    } catch (_) {}
    final tail =
        uri.split(RegExp(r'[/:]')).where((e) => e.isNotEmpty).lastOrNull;
    return tail ?? 'video';
  }

  void _retryPendingSoon() {
    if (_pendingMediaUri == null || !_pendingAutoRetry || !mounted) return;
    if (_transitioning || _playingPending) return;
    _pendingAutoRetry = false;
    Future<void>.microtask(_playPending);
  }

  Future<void> _playPending() async {
    final uri = _pendingMediaUri;
    if (uri == null || _playingPending || !mounted) return;
    _playingPending = true;
    try {
      for (var i = 0; i < 20 && _transitioning && mounted; i++) {
        await Future<void>.delayed(const Duration(milliseconds: 250));
      }
      if (!mounted) return;
      if (_transitioning) {
        _pendingAutoRetry = true; // retried when the transition finishes
        return;
      }
      if (WizBulb.syncTargets(_bulbs).isEmpty) {
        final name = _pendingMediaName;
        _pendingAutoRetry = true; // retried once bulbs are added
        setState(() => _status = _bulbs.isEmpty
            ? 'Add at least one bulb first, then play $name.'
            : 'Include at least one bulb in screen sync, then play $name.');
        ScaffoldMessenger.maybeOf(context)
          ?..hideCurrentSnackBar()
          ..showSnackBar(SnackBar(
              content: Text('Add a bulb to play $name.'),
              action: SnackBarAction(
                  label: 'Play $name', onPressed: _playPending)));
        return;
      }
      setState(() => _syncBackend = 'usb');
      try {
        if (_playerRunning) {
          await _captureService.stopMedia();
          await _refreshSession();
        } else if (_syncRunning) {
          await _captureService.stopCapture();
          await _refreshSession();
        }
      } catch (error) {
        if (mounted) setState(() => _status = 'Local player: $error');
        return;
      }
      if (!mounted) return;
      final played = await _pickAndPlayUsb(replayUri: uri);
      if (!mounted) return;
      if (played && _pendingMediaUri == uri) {
        setState(() => _pendingMediaUri = null);
        ScaffoldMessenger.maybeOf(context)?.hideCurrentSnackBar();
      }
    } finally {
      _playingPending = false;
    }
  }

  Future<void> _refreshSession() async {
    try {
      await _captureService.refreshSession();
    } catch (error) {
      if (mounted) {
        setState(() => _status = 'Native status unavailable: $error');
      }
    }
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state == AppLifecycleState.resumed) {
      _refreshSession().then((_) => _checkPendingMedia());
    }
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    _runningSessionId = null;
    unawaited(_flushSettingsSave());
    _captureService.dispose();
    _runtimeStats.dispose();
    _syncActionFocus.dispose();
    _bodyFocus.dispose();
    _diagnosticsScroll?.cancel();
    _lampHighlightTimer?.cancel();
    for (final node in _headerFocus) {
      node.dispose();
    }
    super.dispose();
  }

  bool get _transitioning =>
      _busy || _sessionState == 'starting' || _sessionState == 'stopping';

  List<WizBulb> _requireSyncTargets() {
    if (_bulbs.isEmpty) throw StateError('Add at least one bulb first');
    final targets = WizBulb.syncTargets(_bulbs);
    if (targets.isEmpty) {
      throw StateError('Include at least one bulb in screen sync');
    }
    return targets;
  }

  Future<void> _toggleSync() async {
    if (_transitioning) return;
    if (!_syncRunning && !_playerRunning && _bulbs.isEmpty) {
      await _showLampSetup();
      return;
    }
    setState(() => _busy = true);
    try {
      if (_syncRunning) {
        await _captureService.stopCapture();
        await _refreshSession();
        return;
      }
      if (_playerRunning) {
        throw StateError('Stop the player before starting screen capture');
      }
      final targets = _requireSyncTargets();
      final granted = await _captureService.requestPermission();
      if (!mounted) return;
      if (!granted) throw StateError('Screen capture permission denied');
      setState(() {
        _restartNeeded = false;
        _status = 'Starting screen capture...';
      });
      _settingsRevisionAtStart = _settingsRevision;
      final accepted = await _captureService.startCapture(
          bulbs: targets, settings: _settings);
      if (!accepted) throw StateError('Capture start was rejected');
      await _refreshSession();
    } catch (error) {
      _settingsRevisionAtStart = null;
      if (mounted) setState(() => _status = 'Screen sync: $error');
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<bool> _pickAndPlayUsb({String? replayUri}) async {
    if (_transitioning) return false;
    if (!_playerRunning && !_syncRunning && _bulbs.isEmpty) {
      await _showLampSetup();
      return false;
    }
    setState(() => _busy = true);
    try {
      if (_playerRunning) {
        await _captureService.stopMedia();
        await _refreshSession();
        return false;
      }
      if (_syncRunning) {
        throw StateError('Stop screen capture before starting the player');
      }
      final targets = _requireSyncTargets();
      final uri = replayUri ?? await _captureService.pickMedia();
      if (!mounted || uri == null || uri.isEmpty) return false;
      _lastMediaUri = uri;
      setState(() {
        _restartNeeded = false;
        _status = 'Starting local player...';
      });
      _settingsRevisionAtStart = _settingsRevision;
      final accepted = await _captureService.playMedia(
          mediaUri: uri, bulbs: targets, settings: _settings);
      if (!accepted) throw StateError('Player start was rejected');
      await _refreshSession();
      return true;
    } on PlatformException catch (error) {
      _settingsRevisionAtStart = null;
      if (mounted) {
        setState(() => _status = error.code == 'NO_PICKER'
            ? "No file picker on this device. Open the video from your TV's file browser and choose WizLight."
            : 'Local player: ${error.message ?? error.code}');
      }
    } catch (error) {
      _settingsRevisionAtStart = null;
      if (mounted) setState(() => _status = 'Local player: $error');
    } finally {
      if (mounted) setState(() => _busy = false);
    }
    return false;
  }

  Future<void> _applySettings() async {
    if (_transitioning) return;
    final player = _playerRunning;
    if (player) {
      await _pickAndPlayUsb();
    } else if (_syncRunning) {
      await _toggleSync();
    }
    if (!mounted || _syncRunning || _playerRunning) return;
    if (player) {
      await _pickAndPlayUsb(replayUri: _lastMediaUri);
    } else {
      await _toggleSync();
    }
  }

  Future<void> _exportDiagnostics() async {
    final report = <String, Object?>{
      'schemaVersion': 1,
      'generatedAt': DateTime.now().toUtc().toIso8601String(),
      'platform': 'android',
      'appVersion': '1.0.0+1',
      'bulbs': _bulbs.map((bulb) => bulb.toJson()).toList(growable: false),
      'screenSyncSettings': _settings.toJson(),
      'runtimeStats': _runtimeStats.value?.toJson() ?? <String, Object?>{},
      'notes': <String>[
        'WiZ local communication must be enabled on the trusted LAN.',
        'Hardware color accuracy still requires the camera validation flow.',
      ],
    };
    final file = File(
      '${Directory.systemTemp.path}/wizlight-diagnostics-${DateTime.now().millisecondsSinceEpoch}.json',
    );
    await file
        .writeAsString(const JsonEncoder.withIndent('  ').convert(report));
    if (!mounted) {
      return;
    }
    setState(() => _status = 'Diagnostics exported: ${file.path}');
  }

  Widget _pendingSettingsNotice() => Column(children: [
        if (_restartNeeded)
          ListTile(
            title: const Text('Restart needed'),
            subtitle: const Text('Restart to apply HDR-aware capture changes.'),
            trailing: FilledButton(
                onPressed: _transitioning ? null : _applySettings,
                child: const Text('Restart sync')),
          ),
        if (_syncBackend == 'usb')
          const Padding(
            padding: EdgeInsets.all(8),
            child: Text(
                'USB video uses Single mode. Regions, letterbox and HDR-aware capture apply to screen capture.'),
          ),
      ]);

  @override
  Widget build(BuildContext context) {
    return Stack(
      fit: StackFit.expand,
      children: [const WizLightBackdrop(), _buildPage()],
    );
  }

  bool get _tvSetup =>
      widget.isTelevision && _bulbs.isEmpty && !_syncRunning && !_playerRunning;

  Widget _buildTvSetup() => Card(
        child: Padding(
          padding: const EdgeInsets.all(24),
          child:
              Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
            _sectionTitle(Icons.lightbulb_outline, 'Set up your lights'),
            const SizedBox(height: 12),
            const Text(
                'Pair the bulbs in the WiZ app and enable local communication. '
                'Connect this TV to the same network as your lights.'),
            const SizedBox(height: 20),
            Wrap(spacing: 16, runSpacing: 12, children: [
              FilledButton.icon(
                focusNode: _syncActionFocus,
                autofocus: true,
                onPressed: _discover,
                icon: const Icon(Icons.search),
                label: Text(_discovering ? 'Searching…' : 'Find lights'),
              ),
              OutlinedButton.icon(
                onPressed: _addIp,
                icon: const Icon(Icons.add),
                label: const Text('Add by IP'),
              ),
            ]),
            if (_status != null && _status != 'Sync stopped') ...[
              const SizedBox(height: 16),
              Text(_status!),
            ],
            if (_pendingMediaUri != null) ...[
              const SizedBox(height: 12),
              Text('Waiting to play $_pendingMediaName'),
            ],
          ]),
        ),
      );

  Widget _buildPage() {
    if (_loading) {
      return const Scaffold(
        backgroundColor: Colors.transparent,
        body: Center(child: CircularProgressIndicator()),
      );
    }

    // Build the small settings form eagerly so off-screen controls remain in
    // focus traversal. A lazy ListView can strand a remote at its last child.
    return PopScope(
      canPop: false,
      onPopInvokedWithResult: (didPop, _) {
        if (didPop) return;
        if (!_syncActionFocus.hasFocus && _syncActionFocus.context != null) {
          _focusSyncAction();
        } else {
          SystemNavigator.pop();
        }
      },
      child: Scaffold(
        backgroundColor: Colors.transparent,
        appBar: AppBar(
          backgroundColor: Colors.transparent,
          title: Row(children: [
            Image.asset(
              'assets/branding/wizlight_mark.png',
              width: 32,
              height: 32,
              excludeFromSemantics: true,
              errorBuilder: (_, __, ___) =>
                  const Icon(Icons.lightbulb_outline, size: 32),
            ),
            const SizedBox(width: 10),
            const Flexible(child: Text('WizLight')),
          ]),
          actions: <Widget>[_buildHeaderActions()],
        ),
        body: SafeArea(
          child: LayoutBuilder(builder: (context, constraints) {
            final wide = constraints.maxWidth >= 900;
            return FocusTraversalGroup(
                policy: ReadingOrderTraversalPolicy(),
                child: Focus(
                    focusNode: _bodyFocus,
                    onKeyEvent: _bodyKey,
                    child: SingleChildScrollView(
                      padding: EdgeInsets.all(wide ? 32 : 16),
                      child: Center(
                        child: ConstrainedBox(
                          constraints: const BoxConstraints(maxWidth: 960),
                          child: Column(
                            crossAxisAlignment: CrossAxisAlignment.stretch,
                            children: [
                              _pendingSettingsNotice(),
                              if (_tvSetup)
                                _buildTvSetup()
                              else ...[
                                _buildSyncHero(),
                                const SizedBox(height: 16),
                                _buildLights(),
                                const SizedBox(height: 16),
                                _buildSyncControls(),
                                const SizedBox(height: 16),
                                _buildLiveDiagnostics(),
                                const SizedBox(height: 16),
                                Align(
                                    alignment: Alignment.centerLeft,
                                    child: TextButton.icon(
                                      onPressed: _focusSyncAction,
                                      icon: const Icon(Icons.arrow_upward),
                                      label: const Text('Back to sync'),
                                    )),
                              ],
                            ],
                          ),
                        ),
                      ),
                    )));
          }),
        ),
      ),
    );
  }

  Widget _sectionTitle(IconData icon, String title) {
    return Row(children: [
      Icon(icon, size: 20, color: Theme.of(context).colorScheme.primary),
      const SizedBox(width: 10),
      Expanded(
          child: Text(title, style: Theme.of(context).textTheme.titleLarge)),
    ]);
  }

  Widget _buildLights() {
    return Card(
      child: Padding(
        padding: const EdgeInsets.all(16),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            _sectionTitle(Icons.lightbulb_outline, 'Lights'),
            const SizedBox(height: 12),
            if (_bulbs.isEmpty)
              const Card(
                child: ListTile(
                  title: Text('No lamps added'),
                  subtitle:
                      Text('Tap Discover to find lamps or + to add one by IP.'),
                ),
              ),
            for (final bulb in _bulbs) ...[
              if (bulb != _bulbs.first) const SizedBox(height: 12),
              _buildBulbTile(bulb),
            ],
          ],
        ),
      ),
    );
  }

  Widget _buildLiveDiagnostics() {
    return Card(
      child: FocusRing(
        radius: 22,
        child: ExpansionTile(
          leading: Icon(Icons.monitor_heart_outlined,
              color: Theme.of(context).colorScheme.primary, size: 20),
          title: const Text('Live diagnostics'),
          tilePadding: const EdgeInsets.symmetric(horizontal: 16),
          childrenPadding: const EdgeInsets.fromLTRB(16, 0, 16, 16),
          shape: const Border(),
          collapsedShape: const Border(),
          expansionAnimationStyle:
              const AnimationStyle(duration: _diagnosticsDuration),
          onExpansionChanged: _revealDiagnostics,
          children: [
            Column(
              key: _diagnosticsBody,
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                ValueListenableBuilder<SyncRuntimeStats?>(
                  valueListenable: _runtimeStats,
                  builder: (_, stats, child) => _buildRuntimeCard(stats),
                ),
                const SizedBox(height: 12),
                _buildDiagnosticsCard(),
              ],
            ),
          ],
        ),
      ),
    );
  }

  void _revealDiagnostics(bool expanded) {
    _diagnosticsScroll?.cancel();
    if (!expanded) return;
    _diagnosticsScroll = Timer(_diagnosticsDuration, () {
      WidgetsBinding.instance.addPostFrameCallback((_) {
        final body = _diagnosticsBody.currentContext;
        if (body == null) return;
        Scrollable.ensureVisible(body,
            duration: const Duration(milliseconds: 220), curve: Curves.easeOut);
      });
      WidgetsBinding.instance.ensureVisualUpdate();
    });
  }

  void _focusSyncAction() {
    _syncActionFocus.requestFocus();
    final ctx = _syncActionFocus.context;
    if (ctx != null) Scrollable.ensureVisible(ctx, alignment: 0.1);
  }

  /// Header icons: their own group. Left/Right move between them only, Down
  /// returns to the Start/Stop button, Up does nothing (already at the top).
  Widget _buildHeaderActions() {
    KeyEventResult onKey(FocusNode _, KeyEvent event) {
      if (event is! KeyDownEvent && event is! KeyRepeatEvent) {
        return KeyEventResult.ignored;
      }
      final key = event.logicalKey;
      final index = _headerFocus.indexWhere((node) => node.hasFocus);
      if (key == LogicalKeyboardKey.arrowDown) {
        _focusSyncAction();
        return KeyEventResult.handled;
      }
      if (key == LogicalKeyboardKey.arrowUp) return KeyEventResult.handled;
      if (index >= 0 &&
          (key == LogicalKeyboardKey.arrowLeft ||
              key == LogicalKeyboardKey.arrowRight)) {
        final next = index + (key == LogicalKeyboardKey.arrowRight ? 1 : -1);
        if (next >= 0 && next < _headerFocus.length) {
          _headerFocus[next].requestFocus();
        }
        return KeyEventResult.handled;
      }
      return KeyEventResult.ignored;
    }

    return FocusTraversalGroup(
      policy: ReadingOrderTraversalPolicy(),
      child: Focus(
        canRequestFocus: false,
        skipTraversal: true,
        onKeyEvent: onKey,
        child: Row(mainAxisSize: MainAxisSize.min, children: <Widget>[
          _lampHeaderAction(IconButton(
              focusNode: _headerFocus[0],
              onPressed: _discover,
              icon: const Icon(Icons.search),
              tooltip: 'Discover bulbs')),
          _lampHeaderAction(IconButton(
              focusNode: _headerFocus[1],
              onPressed: _addIp,
              icon: const Icon(Icons.add),
              tooltip: 'Add bulb by IP')),
          IconButton(
              focusNode: _headerFocus[2],
              onPressed: _showSyncGuide,
              icon: const Icon(Icons.help_outline),
              tooltip: 'Sync guide'),
        ]),
      ),
    );
  }

  Widget _lampHeaderAction(IconButton button) {
    final accent = Theme.of(context).colorScheme.primary;
    return AnimatedContainer(
      duration: const Duration(milliseconds: 220),
      foregroundDecoration: BoxDecoration(
        shape: BoxShape.circle,
        border: Border.all(
          width: 2,
          color: _highlightLampActions ? accent : Colors.transparent,
        ),
      ),
      child: button,
    );
  }

  bool _isOffstage(BuildContext context) {
    var hidden = false;
    context.visitAncestorElements((element) {
      final widget = element.widget;
      if (widget is Offstage && widget.offstage) {
        hidden = true;
        return false;
      }
      return true;
    });
    return hidden;
  }

  KeyEventResult _bodyKey(FocusNode _, KeyEvent event) {
    if (event is! KeyDownEvent && event is! KeyRepeatEvent) {
      return KeyEventResult.ignored;
    }
    final direction = switch (event.logicalKey) {
      LogicalKeyboardKey.arrowUp => TraversalDirection.up,
      LogicalKeyboardKey.arrowDown => TraversalDirection.down,
      LogicalKeyboardKey.arrowLeft => TraversalDirection.left,
      LogicalKeyboardKey.arrowRight => TraversalDirection.right,
      _ => null,
    };
    if (direction == null) return KeyEventResult.ignored;
    _moveFocus(direction, repeat: event is KeyRepeatEvent);
    return KeyEventResult.handled;
  }

  // Read each global rectangle once per press. Repeated reads during sorting
  // walk the entire render tree, and rows can move while a menu is expanding.
  void _moveFocus(TraversalDirection direction, {required bool repeat}) {
    final current = FocusManager.instance.primaryFocus;
    final vertical = direction == TraversalDirection.up ||
        direction == TraversalDirection.down;
    final delta = direction == TraversalDirection.up ||
            direction == TraversalDirection.left
        ? -1
        : 1;
    final stops = <({FocusNode node, Rect rect})>[];
    for (final node in _bodyFocus.traversalDescendants) {
      final ctx = node.context;
      if (ctx == null || !ctx.mounted || _isOffstage(ctx)) continue;
      final rect = node.rect;
      if (!rect.isEmpty) stops.add((node: node, rect: rect));
    }
    stops.sort((a, b) => a.rect.top.compareTo(b.rect.top));
    final rows = <List<({FocusNode node, Rect rect})>>[];
    for (final stop in stops) {
      if (rows.isEmpty || stop.rect.center.dy > rows.last.first.rect.bottom) {
        rows.add([stop]);
      } else {
        rows.last.add(stop);
      }
    }
    final index =
        rows.indexWhere((row) => row.any((stop) => stop.node == current));
    if (index < 0) {
      _focusSyncAction();
      return;
    }
    final row = rows[index];
    final here = row.firstWhere((stop) => stop.node == current);
    if (vertical && index + delta < 0) {
      _headerFocus.first.requestFocus();
      return;
    }
    if (vertical && index + delta >= rows.length) return;

    // Left and right stay on this row. Vertical moves keep the nearest column.
    final candidates = vertical ? rows[index + delta] : row;
    FocusNode? target;
    var best = double.infinity;
    for (final stop in candidates) {
      final dx = stop.rect.center.dx - here.rect.center.dx;
      if (!vertical && dx * delta <= 0) continue;
      if (dx.abs() < best) {
        target = stop.node;
        best = dx.abs();
      }
    }
    if (target == null) return;
    target.requestFocus();
    final ctx = target.context!;
    final scroll = Scrollable.of(ctx);
    final box = scroll.context.findRenderObject()! as RenderBox;
    final top = box.localToGlobal(Offset.zero).dy;
    final rect = candidates.firstWhere((stop) => stop.node == target).rect;
    // Keep visible controls still. A held key must outrun any older animation.
    if (rect.top < top + 12 ||
        rect.bottom > top + box.size.height - 12 ||
        scroll.position.isScrollingNotifier.value) {
      Scrollable.ensureVisible(ctx,
          alignment: 0.5,
          curve: Curves.easeOut,
          duration: repeat ? Duration.zero : const Duration(milliseconds: 100));
    }
  }

  Widget _buildSyncHero() {
    return Card(
      child: Padding(
        padding: const EdgeInsets.all(16),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: <Widget>[
            // Keep the focused controls and the rest of the form stable on every telemetry tick.
            ValueListenableBuilder<SyncRuntimeStats?>(
              valueListenable: _runtimeStats,
              builder: (_, stats, child) => _buildSummary(stats),
            ),
            if (_pendingMediaUri != null) ...<Widget>[
              const SizedBox(height: 10),
              SizedBox(
                width: double.infinity,
                child: FilledButton.tonalIcon(
                  onPressed: _transitioning ? null : _playPending,
                  icon: const Icon(Icons.play_circle_outline),
                  label: Text('Play $_pendingMediaName',
                      overflow: TextOverflow.ellipsis),
                ),
              ),
            ],
            const SizedBox(height: 14),
            SegmentedButton<String>(
              showSelectedIcon: false,
              expandedInsets: EdgeInsets.zero,
              segments: <ButtonSegment<String>>[
                ButtonSegment(
                  value: 'screen',
                  label: Text(MediaQuery.sizeOf(context).width < 500
                      ? 'Screen'
                      : 'Screen capture'),
                  icon: const Icon(Icons.screenshot_monitor),
                ),
                const ButtonSegment(
                  value: 'usb',
                  label: Text('USB video'),
                  icon: Icon(Icons.usb),
                ),
              ],
              selected: <String>{_syncBackend},
              onSelectionChanged:
                  (_syncRunning || _playerRunning || _transitioning)
                      ? null
                      : (selection) =>
                          setState(() => _syncBackend = selection.first),
            ),
            const SizedBox(height: 6),
            Text(
              _syncBackend == 'usb'
                  ? 'Play an unprotected video from USB.'
                  : 'Sync lamps to your screen. Some apps and HDMI inputs block capture.',
              style: Theme.of(context).textTheme.bodySmall,
            ),
            const SizedBox(height: 10),
            // Keep the remote focus stop mounted while the native dialog is
            // open. Both actions reject repeated activations while busy.
            SizedBox(
              width: double.infinity,
              child: _syncBackend == 'usb'
                  ? FilledButton.icon(
                      autofocus: true,
                      focusNode: _syncActionFocus,
                      onPressed: () => _pickAndPlayUsb(),
                      icon: Icon(
                          _playerRunning ? Icons.stop : Icons.video_library),
                      label: Text(_transitioning
                          ? 'Please wait…'
                          : _playerRunning
                              ? 'Stop USB Player'
                              : 'Pick & Play USB Video'),
                    )
                  : FilledButton.icon(
                      autofocus: true,
                      focusNode: _syncActionFocus,
                      onPressed: _toggleSync,
                      icon: Icon(_syncRunning ? Icons.stop : Icons.play_arrow),
                      label: Text(_transitioning
                          ? 'Please wait…'
                          : _syncRunning
                              ? 'Stop Screen Sync'
                              : 'Start Screen Sync'),
                    ),
            ),
          ],
        ),
      ),
    );
  }

  Widget _buildSummary(SyncRuntimeStats? stats) {
    final color = stats?.primaryOutputColor;
    return Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
      Row(
        children: <Widget>[
          Icon(
            _playerRunning ? Icons.usb : Icons.sync,
            size: 20,
            color: Theme.of(context).colorScheme.primary,
          ),
          const SizedBox(width: 10),
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: <Widget>[
                Text(
                  _syncRunning
                      ? 'Screen sync running'
                      : _playerRunning
                          ? 'USB player running'
                          : 'Ready to sync',
                  style: Theme.of(context).textTheme.titleLarge,
                ),
                Text(
                  _status ?? '${_bulbs.length} lamps added',
                  style: Theme.of(context).textTheme.bodySmall,
                ),
              ],
            ),
          ),
          if (color != null)
            Container(
              width: 44,
              height: 32,
              decoration: BoxDecoration(
                color: color,
                borderRadius: BorderRadius.circular(6),
                border: Border.all(color: Theme.of(context).dividerColor),
              ),
            ),
        ],
      ),
      if (stats != null) ...[
        const SizedBox(height: 14),
        Wrap(
          spacing: 8,
          runSpacing: 8,
          children: [
            _buildStatChip('Target FPS', '${stats.currentFps}'),
            _buildStatChip('Send', '${stats.sendRateHz.toStringAsFixed(1)} Hz'),
            _buildStatChip('Motion', stats.motionScore.toStringAsFixed(3)),
            _buildStatChip(
                'Mode', stats.mode == 'zones' ? 'Regions' : 'Single'),
            _buildStatChip('Color', stats.sourceColorSpace),
          ],
        ),
      ],
      if (stats?.captureLooksBlack == true) ...<Widget>[
        const SizedBox(height: 10),
        Container(
          padding: const EdgeInsets.all(10),
          decoration: BoxDecoration(
            color: Colors.orange.withValues(alpha: 0.15),
            borderRadius: BorderRadius.circular(8),
            border: Border.all(color: Colors.orange),
          ),
          child: const Row(
            children: <Widget>[
              Icon(Icons.visibility_off, color: Colors.orange),
              SizedBox(width: 10),
              Expanded(
                child: Text(
                  'Screen looks black. The scene may be dark or the player '
                  'may hide video from screen capture. For local files, try USB video.',
                  style: TextStyle(fontSize: 12),
                ),
              ),
            ],
          ),
        ),
      ],
      if (_sendFailure != null) ...<Widget>[
        const SizedBox(height: 10),
        Row(children: <Widget>[
          const Icon(Icons.wifi_off, color: Colors.orange),
          const SizedBox(width: 10),
          Expanded(
              child: Text("Can't reach the lamp: $_sendFailure",
                  style: const TextStyle(fontSize: 12))),
        ]),
      ],
    ]);
  }

  String? get _sendFailure {
    final error = _runtimeStats.value?.sendError;
    return (error == null || error.isEmpty) ? null : error;
  }

  Widget _buildStatChip(String label, String value) {
    return Chip(
      label: Text('$label: $value'),
      visualDensity: VisualDensity.compact,
    );
  }

  Widget _buildBulbTile(WizBulb bulb) {
    final inRegions = _syncBackend == 'screen' && _settings.mode == 'zones';
    return Card(
      key: ValueKey(bulb.ip),
      child: Column(children: [
        ListTile(
          leading: const Icon(Icons.lightbulb),
          title: Text(bulb.name),
          subtitle: Text(bulb.ip),
        ),
        Padding(
          padding: const EdgeInsets.symmetric(horizontal: 16),
          child: Row(
            children: [
              Expanded(
                child: Text(
                  inRegions ? 'Screen area' : 'Used in Regions mode',
                  style: Theme.of(context).textTheme.bodySmall,
                ),
              ),
              const SizedBox(width: 12),
              Flexible(
                child: LampAreaMenu(
                  value: bulb.region,
                  busy: _transitioning,
                  onChanged: !inRegions
                      ? null
                      : (value) => _saveBulbs([
                            for (final item in _bulbs)
                              item.ip == bulb.ip
                                  ? item.copyWith(region: value)
                                  : item,
                          ]),
                ),
              ),
            ],
          ),
        ),
        Row(
          children: [
            Expanded(
              child: FocusRing(
                  child: CheckboxListTile(
                title: Text(widget.isTelevision && _bulbs.length > 1
                    ? 'Include ${bulb.name} in screen sync'
                    : 'Include in screen sync'),
                controlAffinity: ListTileControlAffinity.leading,
                value: bulb.screenSyncEnabled,
                onChanged: (value) {
                  if (value == null) return;
                  _saveBulbs([
                    for (final item in _bulbs)
                      item.ip == bulb.ip
                          ? item.copyWith(screenSyncEnabled: value)
                          : item,
                  ]);
                },
              )),
            ),
            IconButton(
              tooltip: 'Turn off ${bulb.name}',
              icon: const Icon(Icons.power_settings_new),
              onPressed: () {
                final syncing = _syncRunning || _playerRunning;
                _saveBulbs([
                  for (final item in _bulbs)
                    syncing && item.ip == bulb.ip
                        ? item.copyWith(screenSyncEnabled: false)
                        : item,
                ], turnOffIp: bulb.ip);
              },
            ),
          ],
        ),
        if (verifiedMac(bulb.toJson()) != null)
          FocusRing(
            child: CheckboxListTile(
              title: Text(widget.isTelevision && _bulbs.length > 1
                  ? 'Rose correction for ${bulb.name}'
                  : 'Rose correction'),
              subtitle:
                  const Text('Reduce purple in muted pinks on RGBW lights'),
              controlAffinity: ListTileControlAffinity.leading,
              value: bulb.roseTrim,
              onChanged: (value) => _saveBulbs([
                for (final item in _bulbs)
                  item.ip == bulb.ip ? item.copyWith(roseTrim: value) : item,
              ]),
            ),
          ),
        if (verifiedMac(bulb.toJson()) != null)
          FocusRing(
            child: CheckboxListTile(
              title: Text(widget.isTelevision && _bulbs.length > 1
                  ? 'Gray and white (6500 K) for ${bulb.name}'
                  : 'Gray and white (6500 K)'),
              subtitle: const Text(
                  'Use daylight for gray scenes on compatible lights'),
              controlAffinity: ListTileControlAffinity.leading,
              value: bulb.nativeWhite,
              onChanged: (value) => _saveBulbs([
                for (final item in _bulbs)
                  item.ip == bulb.ip ? item.copyWith(nativeWhite: value) : item,
              ]),
            ),
          ),
      ]),
    );
  }

  Future<void> _showSyncGuide() async {
    await showModalBottomSheet<void>(
      context: context,
      showDragHandle: true,
      builder: (context) {
        return ListView(
          padding: const EdgeInsets.fromLTRB(20, 0, 20, 24),
          children: const <Widget>[
            ListTile(
              leading: Icon(Icons.speed),
              title: Text('Max FPS'),
              subtitle: Text(
                'Higher values react faster. WiZ bulbs are capped around 28 updates per second.',
              ),
            ),
            ListTile(
              leading: Icon(Icons.blur_on),
              title: Text('Smoothing'),
              subtitle: Text(
                'Lower is sharper. Higher is calmer and less flickery.',
              ),
            ),
            ListTile(
              leading: Icon(Icons.palette),
              title: Text('Color Boost'),
              subtitle: Text(
                'Raises saturation for stronger ambience. Too high can make scenes look artificial.',
              ),
            ),
            ListTile(
              leading: Icon(Icons.color_lens_outlined),
              title: Text('Color Source'),
              subtitle: Text(
                'Start with Auto. Manual gamut settings describe captured pixels. They cannot enable HDR capture.',
              ),
            ),
            ListTile(
              leading: Icon(Icons.crop_16_9),
              title: Text('Ignore letterbox bars'),
              subtitle: Text(
                'Skips black movie bars so the bulbs follow actual video content.',
              ),
            ),
          ],
        );
      },
    );
  }

  Widget _ringedSwitch({
    required bool value,
    required ValueChanged<bool>? onChanged,
    required Widget title,
    Widget? subtitle,
  }) {
    return FocusRing(
        child: SwitchListTile(
            value: value,
            onChanged: onChanged,
            title: title,
            subtitle: subtitle));
  }

  Future<void> _showModeInfo() => showDialog<void>(
        context: context,
        builder: (context) => AlertDialog(
          title: const Text('Single and Regions'),
          content: const Text(
            'Single uses one colour from the whole screen for every lamp. '
            'Lamp areas are ignored.\n\n'
            'Regions gives each lamp the colour of its assigned screen area '
            '(left, right, top, bottom or centre). Use Regions when your lamps '
            'sit on different sides of the screen.',
          ),
          scrollable: true,
          actions: [
            TextButton(
              autofocus: true,
              onPressed: () => Navigator.pop(context),
              child: const Text('Close'),
            ),
          ],
        ),
      );

  Widget _buildSyncControls() {
    final screen = _syncBackend == 'screen';
    final converted = screen && _runtimeStats.value?.hdrCaptureActive == true;
    final manualTone = !converted && _settings.sourceColorSpace != 'auto';
    return Card(
      child: Padding(
        padding: const EdgeInsets.all(16),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: <Widget>[
            _sectionTitle(Icons.tune, 'Picture & response'),
            const SizedBox(height: 12),
            Row(
              children: [
                Expanded(
                  child: SegmentedButton<String>(
                    showSelectedIcon: false,
                    expandedInsets: EdgeInsets.zero,
                    style: const ButtonStyle(
                        padding: WidgetStatePropertyAll(
                      EdgeInsets.symmetric(horizontal: 6),
                    )),
                    segments: const <ButtonSegment<String>>[
                      ButtonSegment(
                        value: 'single',
                        label: Text('Single'),
                        icon: Icon(Icons.lightbulb_outline),
                      ),
                      ButtonSegment(
                        value: 'zones',
                        label: Text('Regions'),
                        icon: Icon(Icons.view_column),
                      ),
                    ],
                    selected: <String>{screen ? _settings.mode : 'single'},
                    onSelectionChanged: !screen
                        ? null
                        : (selection) {
                            _changeSettings(
                                _settings.copyWith(mode: selection.first));
                          },
                  ),
                ),
                const SizedBox(width: 4),
                IconButton(
                  onPressed: _showModeInfo,
                  icon: const Icon(Icons.info_outline),
                  tooltip: 'About Single and Regions',
                ),
              ],
            ),
            const SizedBox(height: 12),
            Text('Sync feel', style: Theme.of(context).textTheme.labelLarge),
            const SizedBox(height: 6),
            SegmentedButton<String>(
              showSelectedIcon: false,
              expandedInsets: EdgeInsets.zero,
              segments: <ButtonSegment<String>>[
                ButtonSegment(
                  value: 'auto',
                  label: const Text('Auto'),
                  icon: MediaQuery.sizeOf(context).width < 500
                      ? null
                      : const Icon(Icons.auto_awesome),
                ),
                ButtonSegment(
                  value: 'cinema',
                  label: const Text('Cinema'),
                  icon: MediaQuery.sizeOf(context).width < 500
                      ? null
                      : const Icon(Icons.theaters),
                ),
                ButtonSegment(
                  value: 'action',
                  label: const Text('Action'),
                  icon: MediaQuery.sizeOf(context).width < 500
                      ? null
                      : const Icon(Icons.sports_esports),
                ),
              ],
              selected: <String>{_settings.syncProfile},
              onSelectionChanged: (selection) => _changeSettings(
                _settings.copyWith(syncProfile: selection.first),
              ),
            ),
            const SizedBox(height: 4),
            Text(
              _settings.syncProfile == 'cinema'
                  ? 'Long, calm transitions for slow movies and dramas.'
                  : _settings.syncProfile == 'action'
                      ? 'Near-instant response for games and fast content.'
                      : 'Adapts between calm and fast based on on-screen motion.',
              style: Theme.of(context).textTheme.bodySmall,
            ),
            _ringedSwitch(
              value: _settings.brightnessFollow,
              onChanged: (value) =>
                  _changeSettings(_settings.copyWith(brightnessFollow: value)),
              title: const Text('Follow scene brightness'),
              subtitle: const Text(
                  'Turn off to choose a fixed level. Blank captures hold the last color.'),
            ),
            if (_settings.brightnessFollow) ...[
              FocusRing(
                child: DropdownButtonFormField<String>(
                  initialValue: _settings.blackSceneMode,
                  isExpanded: true,
                  decoration: const InputDecoration(labelText: 'Black scenes'),
                  items: const [
                    DropdownMenuItem(
                        value: 'cinematic', child: Text('Cinematic')),
                    DropdownMenuItem(value: 'ambient', child: Text('Ambient')),
                    DropdownMenuItem(
                        value: 'hold', child: Text('Hold last color')),
                  ],
                  onChanged: (value) {
                    if (value != null) {
                      _changeSettings(
                          _settings.copyWith(blackSceneMode: value));
                    }
                  },
                ),
              ),
              Text(
                switch (_settings.blackSceneMode) {
                  'ambient' => 'Dim the last color to 10%.',
                  'hold' => 'Keep the last color and brightness.',
                  _ => 'Fade out and switch off after 0.7 seconds of black.',
                },
                style: Theme.of(context).textTheme.bodySmall,
              ),
              if (screen && _settings.blackSceneMode != 'hold')
                _ringedSwitch(
                  value: _localVideo,
                  title: const Text('Local video this session'),
                  subtitle: const Text(
                      'Start sync to treat pure black as video. Leave off for protected apps.'),
                  onChanged: !_syncRunning
                      ? null
                      : (value) {
                          setState(() {
                            _localVideo = value;
                            _settingsRevision++;
                          });
                          unawaited(_applyLiveSettings());
                        },
                ),
            ],
            if (!_settings.brightnessFollow)
              _buildSlider(
                label: 'Fixed brightness (%)',
                value: _settings.fixedBrightness.toDouble(),
                min: 10,
                max: 100,
                divisions: 90,
                settingsForValue: (value) =>
                    _settings.copyWith(fixedBrightness: value.round()),
              ),
            const SizedBox(height: 12),
            FocusRing(
                child: DropdownButtonFormField<String>(
              key: ValueKey(converted),
              initialValue: converted ? "srgb" : _settings.sourceColorSpace,
              isExpanded: true,
              decoration: const InputDecoration(labelText: 'Color Source'),
              items: const <DropdownMenuItem<String>>[
                DropdownMenuItem(
                  value: 'auto',
                  child: Text('Auto (detect display)'),
                ),
                DropdownMenuItem(value: 'srgb', child: Text('Standard / sRGB')),
                DropdownMenuItem(
                  value: 'display-p3',
                  child: Text('Display P3 OLED'),
                ),
                DropdownMenuItem(
                    value: 'rec2020', child: Text('Rec.2020 gamut')),
              ],
              onChanged: converted
                  ? null
                  : (value) {
                      if (value != null) {
                        _changeSettings(
                            _settings.copyWith(sourceColorSpace: value));
                      }
                    },
            )),
            _ringedSwitch(
              value: manualTone && _settings.hdrToneMapping,
              onChanged: !manualTone
                  ? null
                  : (value) => _changeSettings(
                      _settings.copyWith(hdrToneMapping: value)),
              title: const Text('HDR tone mapping'),
              subtitle: Text(converted
                  ? 'HDR capture already mapped this picture to sRGB.'
                  : manualTone
                      ? 'Applies a tone curve to the selected color source.'
                      : 'Choose a manual color source to enable this curve.'),
            ),
            _ringedSwitch(
              value: screen && _settings.hdrCapture,
              onChanged: !screen
                  ? null
                  : (value) =>
                      _changeSettings(_settings.copyWith(hdrCapture: value)),
              title: const Text('HDR-aware capture (Android 14+)'),
              subtitle: const Text(
                  'FP16 + BT.2020 PQ. Falls back automatically if unsupported.'),
            ),
            _buildSlider(
              label: 'Max FPS',
              value: _settings.maxFps.toDouble(),
              min: _settings.minFps.toDouble(),
              max: 30,
              divisions:
                  30 - _settings.minFps > 0 ? 30 - _settings.minFps : null,
              settingsForValue: (value) =>
                  _settings.copyWith(maxFps: value.round()),
            ),
            _buildSlider(
              label: 'Smoothing',
              value: _settings.smoothing,
              min: 0.05,
              max: 0.85,
              divisions: 16,
              settingsForValue: (value) => _settings.copyWith(smoothing: value),
            ),
            _buildSlider(
              label: 'Color Boost',
              value: _settings.colorBoost,
              min: 1.0,
              max: 1.8,
              divisions: 16,
              settingsForValue: (value) =>
                  _settings.copyWith(colorBoost: value),
            ),
            _buildSlider(
              label: 'Minimum brightness',
              enabled: _settings.brightnessFollow,
              value: _settings.minBrightness.clamp(0, 60).toDouble(),
              min: 0,
              max: 60,
              divisions: 12,
              settingsForValue: (value) =>
                  _settings.copyWith(minBrightness: value.round()),
            ),
            _ringedSwitch(
              value: screen && _settings.ignoreLetterbox,
              onChanged: !screen
                  ? null
                  : (value) => _changeSettings(
                      _settings.copyWith(ignoreLetterbox: value)),
              title: const Text('Ignore letterbox bars'),
            ),
          ],
        ),
      ),
    );
  }

  Widget _buildSlider({
    required String label,
    required double value,
    required double min,
    required double max,
    required SyncSettings Function(double) settingsForValue,
    int? divisions,
    bool enabled = true,
  }) {
    return RemoteSlider(
      label: label,
      value: value,
      min: min,
      max: max,
      divisions: divisions,
      onChanged: !enabled
          ? null
          : (value) =>
              _changeSettings(settingsForValue(value), debounceSave: true),
      onChangeEnd: (_) {
        unawaited(_applyLiveSettings());
        unawaited(_flushSettingsSave());
      },
    );
  }

  Widget _buildRuntimeCard(SyncRuntimeStats? stats) {
    final color = stats?.primaryOutputColor;
    final fallbackReason = stats?.hdrFallbackReason;
    return Card(
      child: Padding(
        padding: const EdgeInsets.all(16),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: <Widget>[
            _sectionTitle(Icons.speed, 'Runtime'),
            const SizedBox(height: 8),
            Text('Mode: ${stats?.mode ?? '-'}'),
            Text(
              'Target FPS: ${stats?.currentFps ?? '-'} / requested ${stats?.requestedFps ?? '-'}',
            ),
            Text(
              'Frame: ${stats?.frameTimeMs.toStringAsFixed(1) ?? '-'} ms',
            ),
            Text(
              'Send rate: ${stats?.sendRateHz.toStringAsFixed(1) ?? '-'} Hz',
            ),
            Text('Motion: ${stats?.motionScore.toStringAsFixed(3) ?? '-'}'),
            Text(
              'Smoothing: ${stats?.smoothingFactor.toStringAsFixed(2) ?? '-'}',
            ),
            Text(
              'Color boost: ${stats?.effectiveColorBoost.toStringAsFixed(2) ?? '-'}',
            ),
            Text('Floor: ${stats?.minBrightness ?? '-'}'),
            Text('Delta: ${stats?.deltaThreshold ?? '-'}'),
            Text('Capture: ${stats?.captureBackend ?? '-'}'),
            Text('Extractor: ${stats?.colorAlgorithm ?? '-'}'),
            Text(
                'Color source: ${stats?.sourceColorSpace ?? _settings.sourceColorSpace}'),
            Text(
                'HDR tone map: ${stats?.hdrToneMapping ?? _settings.hdrToneMapping}'),
            Text('Device profile: ${stats?.deviceProfile ?? '-'}'),
            Text(
                'Detected gamut: ${stats?.detectedDisplayGamut ?? '-'}${(stats?.detectedHdrSupport ?? false) ? ' (HDR)' : ''}'),
            Text(
                'HDR types: ${(stats?.supportedHdrTypes.isEmpty ?? true) ? '-' : stats!.supportedHdrTypes.join(', ')}'),
            Text('Primary HDR: ${stats?.primaryHdrType ?? '-'}'),
            Text(
                'Capture buffer: ${stats?.captureBufferFormat ?? '-'}${(stats?.hdrCaptureActive ?? false) ? ' (HDR active)' : ''}'),
            if (fallbackReason != null) Text('HDR fallback: $fallbackReason'),
            Text('Updates queued: ${stats?.updatesSent ?? 0}'),
            Text('Scene cuts: ${stats?.cutsDetected ?? 0}'),
            Text('Profile: ${stats?.syncProfile ?? _settings.syncProfile}'),
            Text(
                'Scene: ${((stats?.sceneNeutral ?? 0) * 100).toStringAsFixed(0)}% neutral, luma ${(stats?.sceneLuma ?? 0).toStringAsFixed(2)}'),
            Text('Datagrams sent: ${stats?.datagramsSent ?? 0}'),
            Text('Send errors: ${stats?.sendErrors ?? 0}'),
            if (_sendFailure != null)
              Text("Can't reach the lamp: $_sendFailure",
                  style: const TextStyle(color: Colors.orange)),
            Text('Frames: ${stats?.framesProcessed ?? 0}'),
            Text('Replayed frames: ${stats?.replayedFrames ?? 0}'),
            if (stats?.captureBackend == 'mediaprojection') ...[
              Text(
                  'Blank or overlay frames skipped: ${stats?.rejectedFrames ?? 0}'),
              Text(
                  'Longest gap between frames: ${stats?.longestGapMs ?? 0} ms'),
              Text('Longest output hold: ${stats?.longestHoldMs ?? 0} ms'),
              if (stats?.lastHoldReason != null)
                Text(
                    '${stats!.outputHeld ? "Lights held" : "Last hold"}: ${stats.lastHoldReason}'),
            ],
            Text(
                'Since last new frame: ${stats?.freshFrameAgeMs == null ? '-' : '${stats!.freshFrameAgeMs} ms'}'),
            if (color != null) ...<Widget>[
              const SizedBox(height: 12),
              Row(
                children: <Widget>[
                  _buildColorSwatch('Output', color),
                  const SizedBox(width: 12),
                  if (stats?.targetColors.isNotEmpty == true)
                    _buildColorSwatch(
                      'Target',
                      stats!.targetColors.values.first,
                    ),
                ],
              ),
            ],
            if (stats?.lastError != null) Text('Error: ${stats!.lastError}'),
          ],
        ),
      ),
    );
  }

  Widget _buildColorSwatch(String label, Color color) {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: <Widget>[
        Text(label, style: Theme.of(context).textTheme.labelSmall),
        const SizedBox(height: 4),
        Container(
          width: 52,
          height: 30,
          decoration: BoxDecoration(
            color: color,
            borderRadius: BorderRadius.circular(6),
            border: Border.all(color: Theme.of(context).dividerColor),
          ),
        ),
      ],
    );
  }

  Widget _buildDiagnosticsCard() {
    return Card(
      child: Padding(
        padding: const EdgeInsets.all(16),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: <Widget>[
            SizedBox(
              width: double.infinity,
              child: OutlinedButton.icon(
                onPressed: _exportDiagnostics,
                icon: const Icon(Icons.description_outlined),
                label: const Text('Export Diagnostics JSON'),
              ),
            ),
          ],
        ),
      ),
    );
  }
}
