import 'package:flutter_test/flutter_test.dart';
import 'package:wizlight_android/services/wiz_bulb_service.dart';
import 'package:wizlight_android/services/sync_service.dart';

void main() {
  test('manual setup requires a complete usable WiZ identity', () {
    for (final mac in [
      null,
      45,
      '',
      'aa:bb',
      '000000000000',
      'FFFFFFFFFFFF',
      'gg0000000001'
    ]) {
      expect(verifiedMac({'mac': mac}), isNull);
    }
    expect(verifiedMac({'mac': 'AA:10:55:22:33:44'}), 'aa1055223344');
  });
  test(
      'screen diagnostics retain why the picture was held after returning to WizLight',
      () {
    final stats = SyncRuntimeStats.fromMap({
      'lastHoldReason': 'Black or overlay only',
      'rejectedFrames': 56,
      'longestGapMs': 22220,
      'longestHoldMs': 21100,
      'outputHeld': false
    });
    expect(stats.rejectedFrames, 56);
    expect(stats.toJson()["longestGapMs"], 22220);
    expect(stats.longestHoldMs, 21100);
    expect(stats.lastHoldReason, 'Black or overlay only');
    expect(stats.outputHeld, isFalse);
  });
}
