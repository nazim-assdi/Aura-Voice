import 'dart:convert';
import 'dart:typed_data';

import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:http/http.dart' as http;

class ApiClient {
  const ApiClient();

  static const String _baseUrl = String.fromEnvironment(
    'AURA_API_BASE_URL',
    defaultValue: 'https://aura-voice-api.onrender.com',
  );

  static const FlutterSecureStorage _secureStorage = FlutterSecureStorage();
  static const String _accessKey = 'aura_access_token';
  static const String _refreshKey = 'aura_refresh_token';

  Uri _uri(String path) => Uri.parse('$_baseUrl$path');

  Future<Map<String, String>> _headers({
    String accept = 'application/json',
    bool includeJson = false,
    bool mobile = true,
  }) async {
    final token = await _secureStorage.read(key: _accessKey);
    return {
      'Accept': accept,
      if (includeJson) 'Content-Type': 'application/json',
      if (mobile) 'X-Client-Type': 'mobile',
      if (token != null && token.isNotEmpty) 'Authorization': 'Bearer $token',
    };
  }

  Future<void> _storeSessionHeaders(http.Response response) async {
    final access = response.headers['x-aura-access-token'];
    final refresh = response.headers['x-aura-refresh-token'];
    if (access != null && access.isNotEmpty) {
      await _secureStorage.write(key: _accessKey, value: access);
    }
    if (refresh != null && refresh.isNotEmpty) {
      await _secureStorage.write(key: _refreshKey, value: refresh);
    }
  }

  Future<bool> _refreshSession() async {
    final refresh = await _secureStorage.read(key: _refreshKey);
    if (refresh == null || refresh.isEmpty) return false;
    try {
      final response = await http
          .post(
            _uri('/api/v1/auth/refresh'),
            headers: const {
              'Accept': 'application/json',
              'Content-Type': 'application/json',
              'X-Client-Type': 'mobile',
            },
            body: jsonEncode({'refresh_token': refresh}),
          )
          .timeout(const Duration(seconds: 15));
      if (response.statusCode != 200) {
        await _clearStoredSession();
        return false;
      }
      await _storeSessionHeaders(response);
      return (await _secureStorage.read(key: _accessKey))?.isNotEmpty == true;
    } catch (_) {
      return false;
    }
  }

  Future<void> _clearStoredSession() async {
    await _secureStorage.delete(key: _accessKey);
    await _secureStorage.delete(key: _refreshKey);
  }

  Future<http.Response> _send(
    Future<http.Response> Function(Map<String, String> headers) send, {
    bool retryOnUnauthorized = true,
  }) async {
    final first = await send(await _headers());
    if (first.statusCode == 401 &&
        retryOnUnauthorized &&
        await _refreshSession()) {
      return send(await _headers());
    }
    return first;
  }

  Future<http.Response> _sendMultipart({
    required String path,
    required Uint8List bytes,
    required String filename,
    required Map<String, String> fields,
    String fileField = 'file',
    String accept = 'application/json',
    Duration timeout = const Duration(seconds: 120),
  }) async {
    Future<http.Response> sendOnce() async {
      final request = http.MultipartRequest('POST', _uri(path));
      request.headers.addAll(await _headers(accept: accept));
      request.fields.addAll(fields);
      request.files.add(
        http.MultipartFile.fromBytes(fileField, bytes, filename: filename),
      );
      final streamed = await request.send().timeout(timeout);
      return http.Response.fromStream(streamed);
    }

    var response = await sendOnce();
    if (response.statusCode == 401 && await _refreshSession()) {
      response = await sendOnce();
    }
    return response;
  }

  Future<http.Response> _sendMultipartFiles({
    required String path,
    required List<Map<String, Object>> uploads,
    required Map<String, String> fields,
    String accept = 'application/json',
    Duration timeout = const Duration(seconds: 180),
  }) async {
    Future<http.Response> sendOnce() async {
      final request = http.MultipartRequest('POST', _uri(path));
      request.headers.addAll(await _headers(accept: accept));
      request.fields.addAll(fields);
      for (final upload in uploads) {
        request.files.add(http.MultipartFile.fromBytes(
          upload['field'] as String,
          upload['bytes'] as Uint8List,
          filename: upload['filename'] as String,
        ));
      }
      return http.Response.fromStream(await request.send().timeout(timeout));
    }

    var response = await sendOnce();
    if (response.statusCode == 401 && await _refreshSession()) {
      response = await sendOnce();
    }
    return response;
  }

  Map<String, dynamic> _decodeMap(http.Response response, String fallback) {
    try {
      final value = jsonDecode(response.body);
      if (value is Map<String, dynamic>) return value;
    } catch (_) {
      // The caller receives a stable fallback rather than a JSON parser error.
    }
    throw Exception(fallback);
  }

  Future<ApiHealthStatus> getHealthStatus() async {
    try {
      final response = await http
          .get(_uri('/health'))
          .timeout(const Duration(seconds: 8));
      if (response.statusCode != 200) {
        return const ApiHealthStatus.offline();
      }
      final decoded = jsonDecode(response.body) as Map<String, dynamic>;
      return ApiHealthStatus(
        online: decoded['ok'] == true,
        speechConfigured: decoded['speech_ready'] == true,
        authReady: decoded['auth_ready'] == true,
        provider: decoded['speech_provider']?.toString() ?? 'none',
        version: decoded['version']?.toString() ?? '',
      );
    } catch (_) {
      return const ApiHealthStatus.offline();
    }
  }

  Future<bool> isApiHealthy() async => (await getHealthStatus()).online;

  Future<Map<String, dynamic>?> currentUser() async {
    try {
      final response = await _send(
        (headers) => http.get(_uri('/api/v1/auth/me'), headers: headers),
      );
      if (response.statusCode == 401) return null;
      if (response.statusCode != 200) {
        throw Exception(_responseMessage(response, 'Could not verify your account.'));
      }
      return jsonDecode(response.body) as Map<String, dynamic>;
    } catch (error) {
      if (error.toString().contains('401')) return null;
      rethrow;
    }
  }

  Future<Map<String, dynamic>> login({
    required String email,
    required String password,
  }) async {
    final response = await http
        .post(
          _uri('/api/v1/auth/login'),
          headers: const {
            'Accept': 'application/json',
            'Content-Type': 'application/json',
            'X-Client-Type': 'mobile',
          },
          body: jsonEncode({'email': email.trim(), 'password': password}),
        )
        .timeout(const Duration(seconds: 20));
    if (response.statusCode != 200) {
      throw Exception(_responseMessage(response, 'Sign in failed.'));
    }
    await _storeSessionHeaders(response);
    final user = jsonDecode(response.body) as Map<String, dynamic>;
    if ((await _secureStorage.read(key: _accessKey))?.isNotEmpty != true) {
      await _clearStoredSession();
      throw Exception('The server did not return a secure mobile session. Please try again.');
    }
    return user;
  }

  Future<Map<String, dynamic>> register({
    required String name,
    required String email,
    required String password,
  }) async {
    final response = await http
        .post(
          _uri('/api/v1/auth/register'),
          headers: const {
            'Accept': 'application/json',
            'Content-Type': 'application/json',
            'X-Client-Type': 'mobile',
          },
          body: jsonEncode({
            'display_name': name.trim(),
            'email': email.trim(),
            'password': password,
          }),
        )
        .timeout(const Duration(seconds: 20));
    if (response.statusCode != 201) {
      throw Exception(_responseMessage(response, 'Account creation failed.'));
    }
    await _storeSessionHeaders(response);
    final user = jsonDecode(response.body) as Map<String, dynamic>;
    if ((await _secureStorage.read(key: _accessKey))?.isNotEmpty != true) {
      await _clearStoredSession();
      throw Exception('The server did not return a secure mobile session. Please try again.');
    }
    return user;
  }

  Future<void> logout({bool allSessions = false}) async {
    try {
      await _send(
        (headers) => http.post(
          _uri(allSessions
              ? '/api/v1/auth/logout-all'
              : '/api/v1/auth/logout'),
          headers: headers,
        ),
        retryOnUnauthorized: false,
      );
    } finally {
      await _clearStoredSession();
    }
  }

  Future<Map<String, dynamic>> getUsage() async {
    final response = await _send(
      (headers) => http.get(_uri('/api/v1/auth/usage'), headers: headers),
    );
    if (response.statusCode != 200) {
      throw Exception(_responseMessage(response, 'Could not load usage.'));
    }
    return jsonDecode(response.body) as Map<String, dynamic>;
  }

  Future<List<Map<String, dynamic>>> listVoices({
    required String language,
  }) async {
    final uri = _uri('/api/v1/speech/voices').replace(
      queryParameters: {'language': language, 'limit': '100'},
    );
    final response = await _send(
      (headers) => http.get(uri, headers: headers),
    );
    if (response.statusCode != 200) {
      throw Exception(_responseMessage(response, 'Could not load Cartesia voices.'));
    }
    final decoded = jsonDecode(response.body) as Map<String, dynamic>;
    final rawVoices = decoded['voices'] as List<dynamic>? ?? const [];
    return rawVoices
        .whereType<Map<String, dynamic>>()
        .toList(growable: false);
  }

  Future<Uint8List> generateSpeech({
    required String text,
    required String language,
    required double speed,
    required double volume,
    required String audioFormat,
    String? emotion,
    String? voiceId,
    String? pronunciationDictionaryId,
    List<String> emphasisPhrases = const [],
  }) async {
    final response = await _send(
      (headers) => http.post(
        _uri('/api/v1/speech/generate'),
        headers: {
          ...headers,
          'Content-Type': 'application/json',
          'Accept': audioFormat == 'mp3' ? 'audio/mpeg' : 'audio/wav',
        },
        body: jsonEncode({
          'text': text,
          'language': language,
          'audio_format': audioFormat,
          'speed': speed,
          'volume': volume,
          if (emotion != null && emotion.isNotEmpty) 'emotion': emotion,
          if (voiceId != null && voiceId.isNotEmpty)
            'voice_profile_id': voiceId,
          if (pronunciationDictionaryId != null &&
              pronunciationDictionaryId.isNotEmpty)
            'pronunciation_dict_id': pronunciationDictionaryId,
          if (emphasisPhrases.isNotEmpty)
            'emphasis_phrases': emphasisPhrases,
        }),
      ),
    );

    if (response.statusCode != 200) {
      throw Exception(_responseMessage(response, 'Speech generation failed.'));
    }
    if (response.bodyBytes.isEmpty) {
      throw Exception('The speech engine returned an empty audio file.');
    }
    return response.bodyBytes;
  }

  Future<List<Map<String, dynamic>>> listVoiceClones() async {
    final response = await _send(
      (headers) => http.get(_uri('/api/v1/voices/clones'), headers: headers),
    );
    if (response.statusCode != 200) {
      throw Exception(_responseMessage(response, 'Could not load private voices.'));
    }
    final decoded = _decodeMap(response, 'The private voice response was invalid.');
    return (decoded['voices'] as List<dynamic>? ?? const [])
        .whereType<Map<String, dynamic>>()
        .toList(growable: false);
  }

  Future<Map<String, dynamic>> createVoiceClone({
    required Uint8List bytes,
    required String filename,
    required String name,
    required String language,
  }) async {
    final response = await _sendMultipart(
      path: '/api/v1/voices/clone',
      bytes: bytes,
      filename: filename,
      fileField: 'file',
      fields: {
        'name': name,
        'language': language,
        'consent_confirmed': 'true',
      },
    );
    if (response.statusCode != 201) {
      throw Exception(_responseMessage(response, 'Voice cloning failed.'));
    }
    return _decodeMap(response, 'Cartesia returned an invalid voice profile.');
  }

  Future<void> deleteVoiceClone(String profileId) async {
    final response = await _send(
      (headers) => http.delete(
        _uri('/api/v1/voices/clones/$profileId'),
        headers: headers,
      ),
    );
    if (response.statusCode != 200) {
      throw Exception(_responseMessage(response, 'Could not delete the voice profile.'));
    }
  }

  Future<Uint8List> changeVoice({
    required Uint8List bytes,
    required String filename,
    required String targetVoiceId,
    required String language,
  }) async {
    final response = await _sendMultipart(
      path: '/api/v1/speech/voice-changer',
      bytes: bytes,
      filename: filename,
      fields: {
        'target_voice_id': targetVoiceId,
        'language': language,
        'consent_confirmed': 'true',
      },
      accept: 'audio/mpeg',
      timeout: const Duration(seconds: 180),
    );
    if (response.statusCode != 200 || response.bodyBytes.isEmpty) {
      throw Exception(_responseMessage(response, 'Voice conversion failed.'));
    }
    return response.bodyBytes;
  }

  Future<Map<String, dynamic>> detectWatermark({
    required Uint8List bytes,
    required String filename,
  }) async {
    final response = await _sendMultipart(
      path: '/api/v1/speech/watermark/detect',
      bytes: bytes,
      filename: filename,
      fields: {'consent_confirmed': 'true'},
      timeout: const Duration(seconds: 120),
    );
    if (response.statusCode != 200) {
      throw Exception(_responseMessage(response, 'Watermark detection failed.'));
    }
    return _decodeMap(response, 'The watermark response was invalid.');
  }

  Future<List<Map<String, dynamic>>> listPronunciationDictionaries() async {
    final response = await _send(
      (headers) => http.get(
        _uri('/api/v1/voices/pronunciation-dictionaries'),
        headers: headers,
      ),
    );
    if (response.statusCode != 200) {
      throw Exception(_responseMessage(response, 'Could not load pronunciation dictionaries.'));
    }
    final decoded = _decodeMap(response, 'The dictionary response was invalid.');
    return (decoded['dictionaries'] as List<dynamic>? ?? const [])
        .whereType<Map<String, dynamic>>()
        .toList(growable: false);
  }

  Future<Map<String, dynamic>> createPronunciationDictionary({
    required String name,
    required String description,
    required List<Map<String, dynamic>> items,
  }) async {
    final response = await _send(
      (headers) => http.post(
        _uri('/api/v1/voices/pronunciation-dictionaries'),
        headers: {...headers, 'Content-Type': 'application/json'},
        body: jsonEncode({
          'name': name,
          'description': description,
          'items': items,
        }),
      ),
    );
    if (response.statusCode != 201) {
      throw Exception(_responseMessage(response, 'Could not create the dictionary.'));
    }
    return _decodeMap(response, 'Cartesia returned an invalid dictionary response.');
  }

  Future<Map<String, dynamic>> updatePronunciationDictionary({
    required String id,
    required String name,
    required String description,
    required List<Map<String, dynamic>> items,
  }) async {
    final response = await _send(
      (headers) => http.patch(
        _uri('/api/v1/voices/pronunciation-dictionaries/$id'),
        headers: {...headers, 'Content-Type': 'application/json'},
        body: jsonEncode({
          'name': name,
          'description': description,
          'items': items,
        }),
      ),
    );
    if (response.statusCode != 200) {
      throw Exception(_responseMessage(response, 'Could not update the dictionary.'));
    }
    return _decodeMap(response, 'The dictionary update response was invalid.');
  }

  Future<void> deletePronunciationDictionary(String id) async {
    final response = await _send(
      (headers) => http.delete(
        _uri('/api/v1/voices/pronunciation-dictionaries/$id'),
        headers: headers,
      ),
    );
    if (response.statusCode != 200) {
      throw Exception(_responseMessage(response, 'Could not delete the dictionary.'));
    }
  }

  String _responseMessage(http.Response response, String fallback) {
    try {
      final decoded = jsonDecode(response.body);
      final detail = decoded is Map<String, dynamic> ? decoded['detail'] : null;
      if (detail is Map<String, dynamic>) {
        return detail['message']?.toString() ??
            detail['code']?.toString() ??
            fallback;
      }
      if (detail is String && detail.isNotEmpty) return detail;
    } catch (_) {
      // Keep the user-facing message generic when the response isn't JSON.
    }
    return '$fallback (HTTP ${response.statusCode})';
  }

  Future<List<Map<String, dynamic>>> listProfessionalClones() async {
    final response = await _send((headers) => http.get(
      _uri('/api/v1/production/voices/pro-clones'), headers: headers,
    ));
    if (response.statusCode != 200) {
      throw Exception(_responseMessage(response, 'Could not load professional voice jobs.'));
    }
    final decoded = _decodeMap(response, 'Professional voice response was invalid.');
    return (decoded['enrollments'] as List<dynamic>? ?? const [])
        .whereType<Map<String, dynamic>>().toList(growable: false);
  }

  Future<Map<String, dynamic>> createProfessionalClone({
    required List<Map<String, Object>> wavFiles,
    required String name,
    required String language,
  }) async {
    final response = await _sendMultipartFiles(
      path: '/api/v1/production/voices/pro-clones',
      uploads: wavFiles,
      fields: {'name': name, 'language': language, 'consent_confirmed': 'true'},
      timeout: const Duration(minutes: 8),
    );
    if (response.statusCode != 201) {
      throw Exception(_responseMessage(response, 'Professional clone enrollment failed.'));
    }
    return _decodeMap(response, 'Professional clone response was invalid.');
  }

  Future<Map<String, dynamic>> refreshProfessionalClone(String id) async {
    final response = await _send((headers) => http.get(
      _uri('/api/v1/production/voices/pro-clones/$id'), headers: headers,
    ));
    if (response.statusCode != 200) {
      throw Exception(_responseMessage(response, 'Could not refresh professional clone status.'));
    }
    return _decodeMap(response, 'Professional clone status was invalid.');
  }

  Future<void> deleteProfessionalClone(String id) async {
    final response = await _send((headers) => http.delete(
      _uri('/api/v1/production/voices/pro-clones/$id'), headers: headers,
    ));
    if (response.statusCode != 200) {
      throw Exception(_responseMessage(response, 'Could not delete professional clone.'));
    }
  }

  Future<List<Map<String, dynamic>>> listElevenLabsVoices() async {
    final response = await _send((headers) => http.get(
      _uri('/api/v1/production/elevenlabs/voices'), headers: headers,
    ));
    if (response.statusCode != 200) {
      throw Exception(_responseMessage(response, 'Could not load ElevenLabs voices.'));
    }
    final decoded = _decodeMap(response, 'ElevenLabs voice list was invalid.');
    return (decoded['voices'] as List<dynamic>? ?? const [])
        .whereType<Map<String, dynamic>>().toList(growable: false);
  }

  Future<Uint8List> generateAdvancedSpeech({
    required String text,
    required String voiceId,
    required double stability,
    required double clarity,
    required double style,
    required double speed,
    required double pitchSemitones,
  }) async {
    final response = await _send((headers) => http.post(
      _uri('/api/v1/production/elevenlabs/tts'),
      headers: {...headers, 'Content-Type': 'application/json', 'Accept': 'audio/mpeg'},
      body: jsonEncode({
        'text': text, 'voice_id': voiceId, 'stability': stability,
        'clarity': clarity, 'style': style, 'speed': speed,
        'pitch_semitones': pitchSemitones,
      }),
    ));
    if (response.statusCode != 200 || response.bodyBytes.isEmpty) {
      throw Exception(_responseMessage(response, 'Advanced voice generation failed.'));
    }
    return response.bodyBytes;
  }

  Future<Uint8List> generateSoundEffect({
    required String prompt,
    required double durationSeconds,
    required bool loop,
    required double promptInfluence,
  }) async {
    final response = await _send((headers) => http.post(
      _uri('/api/v1/production/sound-effects'),
      headers: {...headers, 'Content-Type': 'application/json', 'Accept': 'audio/mpeg'},
      body: jsonEncode({
        'prompt': prompt, 'duration_seconds': durationSeconds,
        'loop': loop, 'prompt_influence': promptInfluence,
      }),
    ));
    if (response.statusCode != 200 || response.bodyBytes.isEmpty) {
      throw Exception(_responseMessage(response, 'Sound-effect generation failed.'));
    }
    return response.bodyBytes;
  }

  Future<Uint8List> removeNoise({
    required Uint8List bytes,
    required String filename,
  }) async {
    final response = await _sendMultipart(
      path: '/api/v1/production/audio/noise-removal',
      bytes: bytes,
      filename: filename,
      fields: {'consent_confirmed': 'true'},
      accept: 'audio/mpeg',
      timeout: const Duration(minutes: 3),
    );
    if (response.statusCode != 200 || response.bodyBytes.isEmpty) {
      throw Exception(_responseMessage(response, 'AI noise removal failed.'));
    }
    return response.bodyBytes;
  }

  Future<Uint8List> processAudio({
    required Uint8List bytes,
    required String filename,
    required double pitchSemitones,
    required double clarity,
  }) async {
    final response = await _sendMultipart(
      path: '/api/v1/production/audio/process',
      bytes: bytes,
      filename: filename,
      fields: {
        'pitch_semitones': pitchSemitones.toString(),
        'clarity': clarity.toString(),
      },
      accept: 'audio/mpeg',
      timeout: const Duration(minutes: 3),
    );
    if (response.statusCode != 200 || response.bodyBytes.isEmpty) {
      throw Exception(_responseMessage(response, 'Audio processing failed.'));
    }
    return response.bodyBytes;
  }

  Future<Map<String, dynamic>> createLipSyncJob({
    required Uint8List videoBytes,
    required String videoFilename,
    required Uint8List audioBytes,
    required String audioFilename,
    required String model,
  }) async {
    final response = await _sendMultipartFiles(
      path: '/api/v1/production/lipsync',
      uploads: [
        {'field': 'video', 'bytes': videoBytes, 'filename': videoFilename},
        {'field': 'audio', 'bytes': audioBytes, 'filename': audioFilename},
      ],
      fields: {'consent_confirmed': 'true', 'model': model},
      timeout: const Duration(minutes: 4),
    );
    if (response.statusCode != 201) {
      throw Exception(_responseMessage(response, 'Lip-sync job creation failed.'));
    }
    return _decodeMap(response, 'Lip-sync job response was invalid.');
  }

  Future<Map<String, dynamic>> refreshLipSyncJob(String jobId) async {
    final response = await _send((headers) => http.get(
      _uri('/api/v1/production/lipsync/$jobId'), headers: headers,
    ));
    if (response.statusCode != 200) {
      throw Exception(_responseMessage(response, 'Could not refresh lip-sync job.'));
    }
    return _decodeMap(response, 'Lip-sync status response was invalid.');
  }
}

class ApiHealthStatus {
  const ApiHealthStatus({
    required this.online,
    required this.speechConfigured,
    required this.authReady,
    required this.provider,
    required this.version,
  });

  const ApiHealthStatus.offline()
      : online = false,
        speechConfigured = false,
        authReady = false,
        provider = 'none',
        version = '';

  final bool online;
  final bool speechConfigured;
  final bool authReady;
  final String provider;
  final String version;
}

