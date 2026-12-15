import 'package:wizlight_android/models/wiz_bulb.dart';
import 'package:wizlight_android/services/wiz_bulb_service.dart';

class FakeVerification extends WizBulbService {
  @override
  Future<WizBulb?> verifyIp(String ip, {int index = 1}) async =>
      ip == '192.0.2.99'
          ? null
          : WizBulb(ip: ip, name: 'Bulb $index', mac: '123456abcdef');
}
