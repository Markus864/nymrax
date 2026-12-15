import 'dart:async';
import 'dart:convert';

import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:http/http.dart' as http;

/// Where the Nymrax server is and how to talk to it.
class ServerSettings {
  const ServerSettings({this.url = '', this.token = '', this.allowHttp = false});

  final String url;
  final String token;

  /// Plain http:// is refused unless the user turns this on (home network only).
  final bool allowHttp;

  bool get isConfigured => url.trim().isNotEmpty;
}

/// Keeps the settings in the platform keystore (Android Keystore / iOS Keychain).
class SettingsStore {
  const SettingsStore();

  static const _storage = FlutterSecureStorage();
  static const _kUrl = 'server_url';
  static const _kToken = 'api_token';
  static const _kHttp = 'allow_http';

  Future<ServerSettings> load() async {
    return ServerSettings(
      url: await _storage.read(key: _kUrl) ?? '',
      token: await _storage.read(key: _kToken) ?? '',
      allowHttp: (await _storage.read(key: _kHttp)) == '1',
    );
  }

  Future<void> save(ServerSettings s) async {
    await _storage.write(key: _kUrl, value: s.url.trim());
    await _storage.write(key: _kToken, value: s.token.trim());
    await _storage.write(key: _kHttp, value: s.allowHttp ? '1' : '0');
  }
}

class ApiException implements Exception {
  const ApiException(this.message, {this.statusCode});

  final String message;
  final int? statusCode;

  @override
  String toString() => message;
}

/// Checks the address and removes any trailing slash. Throws [FormatException].
String normalizeBaseUrl(String raw, {required bool allowHttp}) {
  final text = raw.trim().replaceAll(RegExp(r'/+$'), '');
  final uri = Uri.tryParse(text);
  if (uri == null || !uri.hasScheme || uri.host.isEmpty) {
    throw const FormatException('Enter the full address, for example https://nymrax.example.net:9101');
  }
  if (uri.scheme != 'http' && uri.scheme != 'https') {
    throw const FormatException('The address must start with https:// (or http:// on a home network).');
  }
  if (uri.scheme == 'http' && !allowHttp) {
    throw const FormatException(
        'Plain http:// is off. Use https://, or turn on "Allow http on my home network" in Settings.');
  }
  return text;
}

/// Small client for the Nymrax HTTP API. Every call except /health sends the
/// bearer token.
class NymraxApi {
  NymraxApi(this.settings, {http.Client? client}) : _client = client ?? http.Client();

  final ServerSettings settings;
  final http.Client _client;

  Uri _uri(String path) =>
      Uri.parse('${normalizeBaseUrl(settings.url, allowHttp: settings.allowHttp)}$path');

  Future<Map<String, dynamic>> _call(
    String method,
    String path, {
    Map<String, Object?>? body,
    Duration timeout = const Duration(seconds: 30),
  }) async {
    final request = http.Request(method, _uri(path));
    request.headers['Accept'] = 'application/json';
    if (settings.token.isNotEmpty) {
      request.headers['Authorization'] = 'Bearer ${settings.token}';
    }
    if (body != null) {
      request.headers['Content-Type'] = 'application/json';
      request.body = jsonEncode(body);
    }
    final http.Response response;
    try {
      response = await http.Response.fromStream(await _client.send(request).timeout(timeout));
    } on TimeoutException {
      throw const ApiException('The server took too long to answer.');
    } on http.ClientException catch (e) {
      throw ApiException('Could not reach the server: ${e.message}');
    }
    Object? decoded;
    try {
      decoded = response.body.isEmpty ? <String, dynamic>{} : jsonDecode(utf8.decode(response.bodyBytes));
    } on FormatException {
      throw ApiException('The server sent something that is not JSON (HTTP ${response.statusCode}).',
          statusCode: response.statusCode);
    }
    final map = decoded is Map<String, dynamic> ? decoded : <String, dynamic>{'data': decoded};
    if (response.statusCode == 401) {
      throw const ApiException('The server refused the token. Check the API token in Settings.',
          statusCode: 401);
    }
    if (response.statusCode >= 400) {
      throw ApiException('${map['error'] ?? 'Request failed'} (HTTP ${response.statusCode})',
          statusCode: response.statusCode);
    }
    return map;
  }

  Future<Map<String, dynamic>> health() =>
      _call('GET', '/health', timeout: const Duration(seconds: 10));

  Future<String> ask(String text, {String session = ''}) async {
    final r = await _call('POST', '/ask',
        body: {'text': text, 'surface': 'phone', 'session': session},
        timeout: const Duration(seconds: 180));
    return (r['answer'] ?? '').toString();
  }

  Future<Map<String, dynamic>> status() => _call('GET', '/status');

  Future<Map<String, dynamic>> approvals() => _call('GET', '/approvals');

  Future<Map<String, dynamic>> decide(String queueId, {required bool approve, String reason = ''}) =>
      _call('POST', '/approvals/${Uri.encodeComponent(queueId)}/${approve ? 'approve' : 'reject'}',
          body: {'reason': reason}, timeout: const Duration(seconds: 120));

  Future<Map<String, dynamic>> startAvatar() =>
      _call('POST', '/avatar/start', body: const {}, timeout: const Duration(seconds: 90));

  Future<Map<String, dynamic>> stopAvatar(String sessionId) =>
      _call('POST', '/avatar/stop', body: {'session_id': sessionId});

  void close() => _client.close();
}
