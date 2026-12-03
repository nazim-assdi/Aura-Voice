import 'dart:typed_data';

import 'package:audioplayers/audioplayers.dart';
import 'package:file_picker/file_picker.dart';
import 'package:file_saver/file_saver.dart';
import 'package:material_ui/material_ui.dart';

import '../../core/services/api_client.dart';
import '../../core/theme/aura_theme.dart';

class ProductionToolsSection extends StatefulWidget {
  const ProductionToolsSection({super.key});

  @override
  State<ProductionToolsSection> createState() => _ProductionToolsSectionState();
}

class _ProductionToolsSectionState extends State<ProductionToolsSection> {
  final _api = const ApiClient();
  final _player = AudioPlayer();
  final _pvcName = TextEditingController(text: 'My Professional Voice');
  final _advancedText = TextEditingController(text: 'Welcome to Aura Voice. This is a professional voice preview.');
  final _sfxPrompt = TextEditingController(text: 'Soft cinematic whoosh with a low airy impact, clean studio sound');

  List<PlatformFile> _pvcFiles = [];
  List<Map<String, dynamic>> _pvcJobs = [];
  List<Map<String, dynamic>> _elevenVoices = [];
  PlatformFile? _noiseFile;
  PlatformFile? _videoFile;
  PlatformFile? _lipAudioFile;
  String _pvcLanguage = 'en';
  String? _elevenVoiceId;
  String _lipModel = 'lipsync-2';
  double _stability = 0.55;
  double _clarity = 0.8;
  double _style = 0.15;
  double _speed = 1.0;
  double _pitch = 0;
  double _sfxDuration = 7;
  double _sfxInfluence = 0.5;
  bool _pvcConsent = false;
  bool _noiseConsent = false;
  bool _lipConsent = false;
  bool _sfxLoop = false;
  bool _busy = false;
  Uint8List? _latestAudio;
  String _latestName = 'aura-production';
  Map<String, dynamic>? _lipJob;
  String? _error;
  String? _notice;

  @override
  void initState() {
    super.initState();
    _reload();
  }

  @override
  void dispose() {
    _player.dispose();
    _pvcName.dispose();
    _advancedText.dispose();
    _sfxPrompt.dispose();
    super.dispose();
  }

  Future<void> _reload() async {
    try {
      final rows = await _api.listProfessionalClones();
      if (mounted) { setState(() => _pvcJobs = rows); }
    } catch (_) {}
    try {
      final rows = await _api.listElevenLabsVoices();
      if (mounted) {
        setState(() {
          _elevenVoices = rows;
          if (!_elevenVoices.any((v) => v['voice_id'] == _elevenVoiceId)) {
            _elevenVoiceId = rows.isEmpty ? null : rows.first['voice_id']?.toString();
          }
        });
      }
    } catch (_) {}
  }

  Future<PlatformFile?> _pickOne(List<String> extensions) async {
    final result = await FilePicker.pickFile(type: FileType.custom, allowedExtensions: extensions);
    return result;
  }

  Future<Uint8List> _read(PlatformFile file, int maxBytes) async {
    final size = await file.length() ?? 0;
    if (size < 1 || size > maxBytes) { throw Exception('Selected file is empty or exceeds the upload limit.'); }
    return file.readAsBytes();
  }

  void _fail(Object error) {
    if (mounted) { setState(() => _error = error.toString().replaceFirst('Exception: ', '')); }
  }

  Future<void> _startProfessionalClone() async {
    if (_pvcFiles.isEmpty || !_pvcConsent || _busy) { return; }
    setState(() { _busy = true; _error = null; _notice = null; });
    try {
      if (_pvcFiles.length > 10) { throw Exception('Choose no more than 10 WAV files.'); }
      final uploads = <Map<String, Object>>[];
      var total = 0;
      for (final file in _pvcFiles) {
        if (!file.name.toLowerCase().endsWith('.wav')) { throw Exception('Professional cloning accepts WAV files only.'); }
        final size = await file.length() ?? 0;
        if (size < 1 || size > 96 * 1024 * 1024) { throw Exception('Each WAV file must be under 96 MB.'); }
        total += size;
        if (total > 300 * 1024 * 1024) { throw Exception('Training files together must be under 300 MB.'); }
        uploads.add({'field': 'files', 'bytes': await file.readAsBytes(), 'filename': file.name});
      }
      final result = await _api.createProfessionalClone(
        wavFiles: uploads, name: _pvcName.text.trim(), language: _pvcLanguage,
      );
      if (!mounted) { return; }
      setState(() {
        _pvcFiles = [];
        _pvcConsent = false;
        _notice = 'Training job created: ${result['id']}.';
      });
      await _reload();
    } catch (error) {
      _fail(error);
    } finally {
      if (mounted) { setState(() => _busy = false); }
    }
  }

  Future<void> _refreshPvc(String id) async {
    try {
      final result = await _api.refreshProfessionalClone(id);
      if (!mounted) { return; }
      setState(() {
        final i = _pvcJobs.indexWhere((row) => row['id'] == id);
        if (i >= 0) _pvcJobs[i] = {..._pvcJobs[i], ...result};
        _notice = 'Professional clone: ${result['status']}.';
      });
    } catch (error) { _fail(error); }
  }

  Future<void> _deletePvc(String id) async {
    try {
      await _api.deleteProfessionalClone(id);
      if (!mounted) { return; }
      setState(() => _notice = 'Professional clone and provider training assets deleted.');
      await _reload();
    } catch (error) { _fail(error); }
  }

  Future<void> _generateTts() async {
    if (_elevenVoiceId == null || _advancedText.text.trim().isEmpty || _busy) { return; }
    setState(() { _busy = true; _error = null; _notice = null; });
    try {
      final bytes = await _api.generateAdvancedSpeech(
        text: _advancedText.text.trim(), voiceId: _elevenVoiceId!,
        stability: _stability, clarity: _clarity, style: _style,
        speed: _speed, pitchSemitones: _pitch,
      );
      if (!mounted) { return; }
      setState(() { _latestAudio = bytes; _latestName = 'aura-advanced-voice'; _notice = 'Advanced voice render completed.'; });
      await _player.play(BytesSource(bytes));
    } catch (error) { _fail(error); }
    finally { if (mounted) { setState(() => _busy = false); } }
  }

  Future<void> _generateSfx() async {
    if (_sfxPrompt.text.trim().length < 4 || _busy) { return; }
    setState(() { _busy = true; _error = null; _notice = null; });
    try {
      final bytes = await _api.generateSoundEffect(
        prompt: _sfxPrompt.text.trim(), durationSeconds: _sfxDuration,
        loop: _sfxLoop, promptInfluence: _sfxInfluence,
      );
      if (!mounted) { return; }
      setState(() { _latestAudio = bytes; _latestName = 'aura-generated-sfx'; _notice = 'Sound effect generated.'; });
      await _player.play(BytesSource(bytes));
    } catch (error) { _fail(error); }
    finally { if (mounted) { setState(() => _busy = false); } }
  }

  Future<void> _removeNoise() async {
    final file = _noiseFile;
    if (file == null || !_noiseConsent || _busy) { return; }
    setState(() { _busy = true; _error = null; _notice = null; });
    try {
      final bytes = await _api.removeNoise(bytes: await _read(file, 25 * 1024 * 1024), filename: file.name);
      if (!mounted) { return; }
      setState(() { _latestAudio = bytes; _latestName = 'aura-noise-isolated'; _noiseConsent = false; _notice = 'Noise isolation completed.'; });
      await _player.play(BytesSource(bytes));
    } catch (error) { _fail(error); }
    finally { if (mounted) { setState(() => _busy = false); } }
  }

  Future<void> _makeLipSync() async {
    final video = _videoFile;
    final audio = _lipAudioFile;
    if (video == null || audio == null || !_lipConsent || _busy) { return; }
    setState(() { _busy = true; _error = null; _notice = null; _lipJob = null; });
    try {
      final result = await _api.createLipSyncJob(
        videoBytes: await _read(video, 120 * 1024 * 1024),
        videoFilename: video.name,
        audioBytes: await _read(audio, 32 * 1024 * 1024),
        audioFilename: audio.name,
        model: _lipModel,
      );
      if (!mounted) { return; }
      setState(() { _lipJob = result; _lipConsent = false; _notice = 'Lip-sync job submitted. Refresh status to retrieve the MP4.'; });
    } catch (error) { _fail(error); }
    finally { if (mounted) { setState(() => _busy = false); } }
  }

  Future<void> _refreshLipSync() async {
    final id = _lipJob?['id']?.toString();
    if (id == null) { return; }
    try {
      final result = await _api.refreshLipSyncJob(id);
      if (!mounted) { return; }
      setState(() { _lipJob = result; _notice = 'Lip-sync job: ${result['status']}.'; });
    } catch (error) { _fail(error); }
  }

  Future<void> _saveAudio() async {
    final bytes = _latestAudio;
    if (bytes == null) { return; }
    try {
      await FileSaver.instance.saveFile(
        name: _latestName, bytes: bytes, fileExtension: 'mp3',
        mimeType: MimeType.custom, customMimeType: 'audio/mpeg',
      );
      if (mounted) { setState(() => _notice = 'MP3 saved.'); }
    } catch (error) { _fail(error); }
  }

  Widget _panel(String title, String subtitle, IconData icon, List<Widget> children) {
    final theme = Theme.of(context);
    return Container(
      width: double.infinity,
      margin: const EdgeInsets.only(bottom: 14),
      padding: const EdgeInsets.all(18),
      decoration: BoxDecoration(
        color: AuraTheme.panel, borderRadius: BorderRadius.circular(20),
        border: Border.all(color: Colors.white.withValues(alpha: 0.06)),
      ),
      child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        Row(children: [
          Icon(icon, color: AuraTheme.mint),
          const SizedBox(width: 10),
          Expanded(child: Text(title, style: theme.textTheme.titleMedium?.copyWith(fontWeight: FontWeight.w800))),
        ]),
        const SizedBox(height: 5),
        Text(subtitle, style: theme.textTheme.bodySmall?.copyWith(color: AuraTheme.muted, height: 1.45)),
        const SizedBox(height: 15),
        ...children,
      ]),
    );
  }

  Widget _slider(String label, double value, double min, double max, int divisions, String suffix, ValueChanged<double> onChanged) {
    return Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
      Row(children: [
        Expanded(child: Text(label)),
        Text('${value.toStringAsFixed(2)}$suffix', style: const TextStyle(color: AuraTheme.mint)),
      ]),
      Slider(value: value, min: min, max: max, divisions: divisions, activeColor: AuraTheme.mint, onChanged: onChanged),
    ]);
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
      const SizedBox(height: 16),
      Text('PRODUCTION TOOLS', style: theme.textTheme.labelLarge?.copyWith(color: AuraTheme.mint, letterSpacing: 1.5, fontWeight: FontWeight.w800)),
      const SizedBox(height: 10),
      _panel('Professional voice enrollment',
        'Cartesia PVC training requires at least 30 minutes of clean single-speaker WAV audio. Original recordings are sent to Cartesia for model training.',
        Icons.workspace_premium_rounded, [
          TextField(controller: _pvcName, decoration: const InputDecoration(labelText: 'Voice name')),
          const SizedBox(height: 10),
          DropdownButtonFormField<String>(
            initialValue: _pvcLanguage,
            decoration: const InputDecoration(labelText: 'Training language'),
            items: const [
              DropdownMenuItem(value: 'en', child: Text('English')),
              DropdownMenuItem(value: 'bn', child: Text('বাংলা')),
              DropdownMenuItem(value: 'ar', child: Text('العربية')),
              DropdownMenuItem(value: 'hi', child: Text('हिन्दी')),
              DropdownMenuItem(value: 'es', child: Text('Español')),
              DropdownMenuItem(value: 'fr', child: Text('Français')),
              DropdownMenuItem(value: 'de', child: Text('Deutsch')),
              DropdownMenuItem(value: 'ja', child: Text('日本語')),
            ],
            onChanged: (v) => setState(() => _pvcLanguage = v ?? 'en'),
          ),
          const SizedBox(height: 10),
          OutlinedButton.icon(
            onPressed: () async {
              final result = await FilePicker.pickFiles(type: FileType.custom, allowedExtensions: const ['wav'], allowMultiple: true);
              if (mounted && result != null) { setState(() => _pvcFiles = result.files); }
            },
            icon: const Icon(Icons.audio_file_rounded),
            label: Text(_pvcFiles.isEmpty ? 'Select multiple WAV samples' : '${_pvcFiles.length} WAV samples selected'),
          ),
          if (_pvcFiles.isNotEmpty)
            Text(_pvcFiles.map((file) => file.name).join(' · '), style: theme.textTheme.bodySmall?.copyWith(color: AuraTheme.muted)),
          CheckboxListTile(
            value: _pvcConsent, onChanged: (v) => setState(() => _pvcConsent = v ?? false),
            contentPadding: EdgeInsets.zero, controlAffinity: ListTileControlAffinity.leading,
            title: const Text('I own this voice or have explicit speaker permission for professional voice training.'),
          ),
          SizedBox(width: double.infinity, child: FilledButton.icon(
            onPressed: _busy || !_pvcConsent || _pvcFiles.isEmpty ? null : _startProfessionalClone,
            icon: const Icon(Icons.model_training_rounded),
            label: Text(_busy ? 'Working…' : 'Start professional training'),
          )),
          if (_pvcJobs.isNotEmpty) ...[
            const SizedBox(height: 12),
            for (final job in _pvcJobs)
              ListTile(
                contentPadding: EdgeInsets.zero,
                title: Text(job['name']?.toString() ?? 'Professional clone'),
                subtitle: Text('${job['status']} · ${((job['duration_seconds'] as num?)?.toInt() ?? 0) ~/ 60} min'),
                trailing: Wrap(spacing: 0, children: [
                  IconButton(tooltip: 'Refresh status', onPressed: () => _refreshPvc(job['id'].toString()), icon: const Icon(Icons.refresh_rounded)),
                  IconButton(tooltip: 'Delete', onPressed: () => _deletePvc(job['id'].toString()), icon: const Icon(Icons.delete_outline_rounded)),
                ]),
              ),
          ],
        ]),
      _panel('Advanced voice controls',
        'ElevenLabs provides native stability and clarity/similarity controls. Pitch is applied with audio DSP after generation.',
        Icons.tune_rounded, [
          DropdownButtonFormField<String>(
            initialValue: _elevenVoices.any((v) => v['voice_id'] == _elevenVoiceId) ? _elevenVoiceId : null,
            isExpanded: true,
            decoration: const InputDecoration(labelText: 'ElevenLabs voice'),
            items: _elevenVoices.map((v) => DropdownMenuItem(
              value: v['voice_id'].toString(),
              child: Text(v['name']?.toString() ?? 'Voice', overflow: TextOverflow.ellipsis),
            )).toList(),
            onChanged: (v) => setState(() => _elevenVoiceId = v),
          ),
          const SizedBox(height: 10),
          TextField(controller: _advancedText, minLines: 3, maxLines: 6, maxLength: 5000,
            decoration: const InputDecoration(labelText: 'Script', alignLabelWithHint: true)),
          _slider('Stability', _stability, 0, 1, 20, '', (v) => setState(() => _stability = v)),
          _slider('Clarity + similarity', _clarity, 0, 1, 20, '', (v) => setState(() => _clarity = v)),
          _slider('Style', _style, 0, 1, 20, '', (v) => setState(() => _style = v)),
          _slider('Speed', _speed, 0.7, 1.2, 10, '×', (v) => setState(() => _speed = v)),
          _slider('Pitch shift', _pitch, -6, 6, 24, ' st', (v) => setState(() => _pitch = v)),
          SizedBox(width: double.infinity, child: FilledButton.icon(
            onPressed: _busy || _elevenVoiceId == null ? null : _generateTts,
            icon: const Icon(Icons.graphic_eq_rounded),
            label: Text(_busy ? 'Rendering…' : 'Generate advanced voice'),
          )),
        ]),
      _panel('Prompt-to-SFX',
        'Generate a sound effect using ElevenLabs SFX v3. Generation consumes provider credits.',
        Icons.surround_sound_rounded, [
          TextField(controller: _sfxPrompt, minLines: 2, maxLines: 4, maxLength: 450,
            decoration: const InputDecoration(labelText: 'Describe the sound')),
          _slider('Duration', _sfxDuration, 0.5, 30, 59, ' s', (v) => setState(() => _sfxDuration = v)),
          _slider('Prompt influence', _sfxInfluence, 0, 1, 20, '', (v) => setState(() => _sfxInfluence = v)),
          CheckboxListTile(value: _sfxLoop, onChanged: (v) => setState(() => _sfxLoop = v ?? false),
            contentPadding: EdgeInsets.zero, title: const Text('Seamless loop')),
          SizedBox(width: double.infinity, child: FilledButton.icon(
            onPressed: _busy ? null : _generateSfx,
            icon: const Icon(Icons.auto_awesome_rounded),
            label: const Text('Generate sound effect'),
          )),
        ]),
      _panel('AI noise removal',
        'ElevenLabs audio isolation removes background noise. The recording is sent to the external provider.',
        Icons.noise_aware_rounded, [
          OutlinedButton.icon(
            onPressed: () async {
              final file = await _pickOne(const ['wav', 'mp3', 'ogg', 'flac', 'm4a', 'webm']);
              if (mounted && file != null) { setState(() => _noiseFile = file); }
            },
            icon: const Icon(Icons.audio_file_rounded),
            label: Text(_noiseFile?.name ?? 'Choose audio to clean'),
          ),
          CheckboxListTile(value: _noiseConsent, onChanged: (v) => setState(() => _noiseConsent = v ?? false),
            contentPadding: EdgeInsets.zero, controlAffinity: ListTileControlAffinity.leading,
            title: const Text('I have permission to upload this recording for noise removal.')),
          SizedBox(width: double.infinity, child: OutlinedButton.icon(
            onPressed: _busy || !_noiseConsent || _noiseFile == null ? null : _removeNoise,
            icon: const Icon(Icons.auto_fix_high_rounded),
            label: const Text('Remove background noise'),
          )),
        ]),
      _panel('Automatic lip-sync',
        'Submit an MP4 video and replacement voice track to Sync Labs. Rendering completes asynchronously.',
        Icons.face_retouching_natural_rounded, [
          OutlinedButton.icon(
            onPressed: () async {
              final file = await _pickOne(const ['mp4']);
              if (mounted && file != null) { setState(() => _videoFile = file); }
            },
            icon: const Icon(Icons.video_file_rounded),
            label: Text(_videoFile?.name ?? 'Choose MP4 video'),
          ),
          const SizedBox(height: 8),
          OutlinedButton.icon(
            onPressed: () async {
              final file = await _pickOne(const ['wav', 'mp3']);
              if (mounted && file != null) { setState(() => _lipAudioFile = file); }
            },
            icon: const Icon(Icons.audio_file_rounded),
            label: Text(_lipAudioFile?.name ?? 'Choose voice track'),
          ),
          const SizedBox(height: 8),
          DropdownButtonFormField<String>(
            initialValue: _lipModel,
            decoration: const InputDecoration(labelText: 'Lip-sync model'),
            items: const [
              DropdownMenuItem(value: 'lipsync-2', child: Text('LipSync 2')),
              DropdownMenuItem(value: 'sync-3', child: Text('Sync 3')),
            ],
            onChanged: (v) => setState(() => _lipModel = v ?? 'lipsync-2'),
          ),
          CheckboxListTile(value: _lipConsent, onChanged: (v) => setState(() => _lipConsent = v ?? false),
            contentPadding: EdgeInsets.zero, controlAffinity: ListTileControlAffinity.leading,
            title: const Text('The visible speaker agreed to AI lip-sync alteration, and I have permission to use both files.')),
          SizedBox(width: double.infinity, child: FilledButton.icon(
            onPressed: _busy || !_lipConsent || _videoFile == null || _lipAudioFile == null ? null : _makeLipSync,
            icon: const Icon(Icons.movie_creation_outlined),
            label: const Text('Create lip-sync video'),
          )),
          if (_lipJob != null) ...[
            const SizedBox(height: 10),
            Text('Job: ${_lipJob!['status']}', style: const TextStyle(color: AuraTheme.mint, fontWeight: FontWeight.w700)),
            if (_lipJob!['output_url'] is String) SelectableText(_lipJob!['output_url'].toString()),
            if (_lipJob!['error'] != null) Text(_lipJob!['error'].toString()),
            OutlinedButton.icon(onPressed: _refreshLipSync, icon: const Icon(Icons.refresh_rounded), label: const Text('Refresh lip-sync status')),
          ],
        ]),
      if (_latestAudio != null)
        _panel('Latest production audio', _latestName, Icons.audio_file_rounded, [
          Row(children: [
            const Expanded(child: Text('Preview or save the most recent generated MP3.')),
            IconButton(onPressed: () => _player.play(BytesSource(_latestAudio!)), icon: const Icon(Icons.play_arrow_rounded)),
            IconButton(onPressed: _saveAudio, icon: const Icon(Icons.download_rounded)),
          ]),
        ]),
      if (_error != null) _ProductionNotice(message: _error!, isError: true),
      if (_notice != null) _ProductionNotice(message: _notice!, isError: false),
      const SizedBox(height: 10),
    ]);
  }
}


class _ProductionNotice extends StatelessWidget {
  const _ProductionNotice({required this.message, required this.isError});
  final String message;
  final bool isError;

  @override
  Widget build(BuildContext context) => Container(
        width: double.infinity,
        margin: const EdgeInsets.only(top: 10),
        padding: const EdgeInsets.all(13),
        decoration: BoxDecoration(
          color: (isError ? Colors.redAccent : AuraTheme.mint).withValues(alpha: 0.08),
          borderRadius: BorderRadius.circular(13),
        ),
        child: Text(
          message,
          style: Theme.of(context).textTheme.bodySmall?.copyWith(
            color: isError ? Colors.redAccent.shade100 : AuraTheme.mint,
            height: 1.45,
          ),
        ),
      );
}
