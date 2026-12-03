import 'dart:typed_data';

import 'package:audioplayers/audioplayers.dart';
import 'package:file_picker/file_picker.dart';
import 'package:file_saver/file_saver.dart';
import 'package:material_ui/material_ui.dart';

import '../../core/services/api_client.dart';
import '../../core/theme/aura_theme.dart';
import 'production_tools_section.dart';

class VoiceLabPage extends StatefulWidget {
  const VoiceLabPage({super.key});

  @override
  State<VoiceLabPage> createState() => _VoiceLabPageState();
}

class _VoiceLabPageState extends State<VoiceLabPage> {
  static const _languages = <String, String>{
    'bn': 'বাংলা · Bangla',
    'en': 'English',
    'ar': 'العربية · Arabic',
    'hi': 'हिन्दी · Hindi',
  };
  static const _extensions = ['wav', 'mp3', 'ogg', 'flac', 'm4a', 'webm'];

  final _api = const ApiClient();
  final _player = AudioPlayer();
  final _cloneName = TextEditingController(text: 'My Voice');
  final _dictionaryName = TextEditingController(text: 'My pronunciations');
  final _dictionaryDescription = TextEditingController();
  final _dictionaryLines = TextEditingController();

  String _language = 'bn';
  String? _targetVoiceId;
  PlatformFile? _cloneFile;
  PlatformFile? _conversionFile;
  PlatformFile? _watermarkFile;
  List<Map<String, dynamic>> _voices = [];
  List<Map<String, dynamic>> _clones = [];
  List<Map<String, dynamic>> _dictionaries = [];
  Uint8List? _convertedAudio;
  Map<String, dynamic>? _watermarkResult;

  bool _cloneConsent = false;
  bool _conversionConsent = false;
  bool _watermarkConsent = false;
  bool _loading = false;
  bool _cloning = false;
  bool _converting = false;
  bool _checkingWatermark = false;
  bool _creatingDictionary = false;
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
    _cloneName.dispose();
    _dictionaryName.dispose();
    _dictionaryDescription.dispose();
    _dictionaryLines.dispose();
    super.dispose();
  }

  Future<PlatformFile?> _pickAudio() async {
    try {
      return await FilePicker.pickFile(
        type: FileType.custom,
        allowedExtensions: _extensions,
      );
    } catch (error) {
      if (mounted) { setState(() => _error = 'Could not open the audio picker: $error'); }
      return null;
    }
  }

  Future<Uint8List> _readAudio(PlatformFile file, {required int maxBytes}) async {
    final length = await file.length();
    if (length == null || length < 1) {
      throw Exception('The selected audio file is empty or unreadable.');
    }
    if (length > maxBytes) {
      throw Exception('The selected file is larger than the supported upload limit.');
    }
    return file.readAsBytes();
  }

  Future<void> _reload() async {
    setState(() {
      _loading = true;
      _error = null;
    });
    try {
      final voices = await _api.listVoices(language: _language);
      if (mounted) { setState(() => _voices = voices); }
    } catch (error) {
      if (mounted) { setState(() => _error = error.toString().replaceFirst('Exception: ', '')); }
    }
    try {
      final clones = await _api.listVoiceClones();
      if (mounted) { setState(() => _clones = clones); }
    } catch (error) {
      if (mounted && _error == null) {
        setState(() => _error = error.toString().replaceFirst('Exception: ', ''));
      }
    }
    try {
      final dictionaries = await _api.listPronunciationDictionaries();
      if (mounted) { setState(() => _dictionaries = dictionaries); }
    } catch (error) {
      if (mounted && _error == null) {
        setState(() => _error = error.toString().replaceFirst('Exception: ', ''));
      }
    }
    if (mounted) {
      setState(() {
        _loading = false;
        final validIds = _availableVoices.map((voice) => voice['id']?.toString()).toSet();
        if (!validIds.contains(_targetVoiceId)) {
          _targetVoiceId = validIds.isEmpty ? null : validIds.first;
        }
      });
    }
  }

  List<Map<String, dynamic>> get _availableVoices {
    final unique = <String, Map<String, dynamic>>{};
    for (final voice in [..._voices, ..._clones.where(
      (item) => item['language']?.toString() == _language,
    )]) {
      final id = voice['voice_id']?.toString() ?? voice['id']?.toString();
      if (id == null || id.isEmpty) { continue; }
      unique[id] = {
        ...voice,
        'id': id,
        'name': voice['name']?.toString() ?? 'Private voice',
      };
    }
    return unique.values.toList(growable: false);
  }

  Future<void> _changeLanguage(String? value) async {
    if (value == null || value == _language) { return; }
    setState(() {
      _language = value;
      _targetVoiceId = null;
    });
    await _reload();
  }

  Future<void> _createClone() async {
    final file = _cloneFile;
    final name = _cloneName.text.trim();
    if (file == null || name.length < 2 || !_cloneConsent || _cloning) { return; }
    setState(() {
      _cloning = true;
      _error = null;
      _notice = null;
    });
    try {
      final bytes = await _readAudio(file, maxBytes: 16 * 1024 * 1024);
      final result = await _api.createVoiceClone(
        bytes: bytes,
        filename: file.name,
        name: name,
        language: _language,
      );
      if (!mounted) { return; }
      setState(() {
        _cloneFile = null;
        _cloneConsent = false;
        _notice = 'Private voice clone created: ${result['name']?.toString() ?? name}.';
      });
      await _reload();
    } catch (error) {
      if (mounted) { setState(() => _error = error.toString().replaceFirst('Exception: ', '')); }
    } finally {
      if (mounted) { setState(() => _cloning = false); }
    }
  }

  Future<void> _deleteClone(Map<String, dynamic> clone) async {
    final id = clone['id']?.toString();
    if (id == null || id.isEmpty) { return; }
    try {
      await _api.deleteVoiceClone(id);
      if (!mounted) { return; }
      setState(() => _notice = 'Private voice deleted from Cartesia and Aura.');
      await _reload();
    } catch (error) {
      if (mounted) { setState(() => _error = error.toString().replaceFirst('Exception: ', '')); }
    }
  }

  Future<void> _convertVoice() async {
    final file = _conversionFile;
    final target = _targetVoiceId;
    if (file == null || target == null || !_conversionConsent || _converting) { return; }
    setState(() {
      _converting = true;
      _error = null;
      _notice = null;
      _convertedAudio = null;
    });
    try {
      final bytes = await _readAudio(file, maxBytes: 16 * 1024 * 1024);
      final result = await _api.changeVoice(
        bytes: bytes,
        filename: file.name,
        targetVoiceId: target,
        language: _language,
      );
      if (!mounted) { return; }
      setState(() {
        _convertedAudio = result;
        _conversionConsent = false;
        _notice = 'Voice conversion finished. Preview or save the MP3.';
      });
      await _player.play(BytesSource(result));
    } catch (error) {
      if (mounted) { setState(() => _error = error.toString().replaceFirst('Exception: ', '')); }
    } finally {
      if (mounted) { setState(() => _converting = false); }
    }
  }

  Future<void> _saveConverted() async {
    final bytes = _convertedAudio;
    if (bytes == null) { return; }
    try {
      await FileSaver.instance.saveFile(
        name: 'aura-voice-converted',
        bytes: bytes,
        fileExtension: 'mp3',
        mimeType: MimeType.custom,
        customMimeType: 'audio/mpeg',
      );
      if (mounted) { setState(() => _notice = 'Converted audio saved.'); }
    } catch (error) {
      if (mounted) { setState(() => _error = 'Could not save converted audio: $error'); }
    }
  }

  Future<void> _detectWatermark() async {
    final file = _watermarkFile;
    if (file == null || !_watermarkConsent || _checkingWatermark) { return; }
    setState(() {
      _checkingWatermark = true;
      _error = null;
      _notice = null;
      _watermarkResult = null;
    });
    try {
      final bytes = await _readAudio(file, maxBytes: 32 * 1024 * 1024);
      final result = await _api.detectWatermark(bytes: bytes, filename: file.name);
      if (!mounted) { return; }
      setState(() {
        _watermarkResult = result;
        _watermarkConsent = false;
        _notice = 'Watermark analysis complete.';
      });
    } catch (error) {
      if (mounted) { setState(() => _error = error.toString().replaceFirst('Exception: ', '')); }
    } finally {
      if (mounted) { setState(() => _checkingWatermark = false); }
    }
  }

  List<Map<String, dynamic>> _parseDictionaryItems() {
    final result = <Map<String, dynamic>>[];
    for (final rawLine in _dictionaryLines.text.split(RegExp(r'\r?\n'))) {
      final line = rawLine.trim();
      if (line.isEmpty) { continue; }
      final separator = line.indexOf('=');
      if (separator <= 0 || separator >= line.length - 1) {
        throw Exception('Use one entry per line in the form: word = pronunciation');
      }
      result.add({
        'text': line.substring(0, separator).trim(),
        'pronunciation': line.substring(separator + 1).trim(),
        'case_sensitive': false,
      });
    }
    return result;
  }

  Future<void> _createDictionary() async {
    final name = _dictionaryName.text.trim();
    if (name.length < 2 || _creatingDictionary) { return; }
    setState(() {
      _creatingDictionary = true;
      _error = null;
      _notice = null;
    });
    try {
      final items = _parseDictionaryItems();
      await _api.createPronunciationDictionary(
        name: name,
        description: _dictionaryDescription.text.trim(),
        items: items,
      );
      if (!mounted) { return; }
      _dictionaryLines.clear();
      setState(() => _notice = 'Pronunciation dictionary created. Select it in Voice Studio when generating speech.');
      await _reload();
    } catch (error) {
      if (mounted) { setState(() => _error = error.toString().replaceFirst('Exception: ', '')); }
    } finally {
      if (mounted) { setState(() => _creatingDictionary = false); }
    }
  }

  Future<void> _deleteDictionary(Map<String, dynamic> dictionary) async {
    final id = dictionary['id']?.toString();
    if (id == null || id.isEmpty) { return; }
    try {
      await _api.deletePronunciationDictionary(id);
      if (!mounted) { return; }
      setState(() => _notice = 'Pronunciation dictionary deleted.');
      await _reload();
    } catch (error) {
      if (mounted) { setState(() => _error = error.toString().replaceFirst('Exception: ', '')); }
    }
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final targetVoices = _availableVoices;
    final selectedTarget = targetVoices.where((item) => item['id']?.toString() == _targetVoiceId);
    return SingleChildScrollView(
      padding: const EdgeInsets.fromLTRB(18, 20, 18, 34),
      child: Center(
        child: ConstrainedBox(
          constraints: const BoxConstraints(maxWidth: 980),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Row(
                children: [
                  Container(
                    width: 48,
                    height: 48,
                    decoration: BoxDecoration(
                      gradient: const LinearGradient(
                        colors: [AuraTheme.mint, AuraTheme.violet],
                      ),
                      borderRadius: BorderRadius.circular(16),
                    ),
                    child: const Icon(Icons.record_voice_over_rounded, color: Color(0xFF07151A), size: 26),
                  ),
                  const SizedBox(width: 13),
                  Expanded(
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Text('Voice Lab', style: theme.textTheme.headlineSmall?.copyWith(fontWeight: FontWeight.w800)),
                        Text('Private voices · Conversion · Pronunciation · Provenance',
                          style: theme.textTheme.bodySmall?.copyWith(color: AuraTheme.muted)),
                      ],
                    ),
                  ),
                  IconButton(
                    tooltip: 'Refresh voice tools',
                    onPressed: _loading ? null : _reload,
                    icon: _loading
                        ? const SizedBox(width: 18, height: 18, child: CircularProgressIndicator(strokeWidth: 2))
                        : const Icon(Icons.refresh_rounded),
                  ),
                ],
              ),
              const SizedBox(height: 18),
              _LabPanel(
                title: 'Private voice cloning',
                subtitle: 'Create a private Cartesia voice from your own voice or a speaker who has explicitly agreed.',
                icon: Icons.fingerprint_rounded,
                children: [
                  TextField(
                    controller: _cloneName,
                    decoration: const InputDecoration(labelText: 'Voice name'),
                  ),
                  const SizedBox(height: 12),
                  _languagePicker(),
                  const SizedBox(height: 12),
                  _FileChoice(
                    label: 'Choose voice sample',
                    fileName: _cloneFile?.name,
                    onPressed: () async {
                      final file = await _pickAudio();
                      if (mounted && file != null) { setState(() => _cloneFile = file); }
                    },
                  ),
                  CheckboxListTile(
                    value: _cloneConsent,
                    onChanged: (value) => setState(() => _cloneConsent = value ?? false),
                    contentPadding: EdgeInsets.zero,
                    controlAffinity: ListTileControlAffinity.leading,
                    title: const Text('I own this voice or have explicit permission from the voice owner.'),
                    subtitle: const Text('The original sample is not stored by Aura after the clone request.'),
                  ),
                  SizedBox(
                    width: double.infinity,
                    child: FilledButton.icon(
                      onPressed: _cloning || !_cloneConsent || _cloneFile == null ? null : _createClone,
                      icon: _cloning
                          ? const SizedBox(width: 18, height: 18, child: CircularProgressIndicator(strokeWidth: 2))
                          : const Icon(Icons.auto_awesome_rounded),
                      label: Text(_cloning ? 'Creating private clone…' : 'Create private voice'),
                    ),
                  ),
                  if (_clones.isNotEmpty) ...[
                    const SizedBox(height: 18),
                    Text('Your private voices', style: theme.textTheme.titleSmall?.copyWith(fontWeight: FontWeight.w800)),
                    const SizedBox(height: 8),
                    for (final clone in _clones)
                      _VoiceRow(
                        title: clone['name']?.toString() ?? 'Private voice',
                        subtitle: 'Private · ${clone['language']?.toString() ?? ''}',
                        onDelete: () => _deleteClone(clone),
                      ),
                  ],
                ],
              ),
              const SizedBox(height: 14),
              _LabPanel(
                title: 'Speech-to-speech voice changer',
                subtitle: 'Convert a recording into a public library voice or one of your own private clones.',
                icon: Icons.transform_rounded,
                children: [
                  _languagePicker(),
                  const SizedBox(height: 12),
                  DropdownButtonFormField<String>(
                    initialValue: targetVoices.any((voice) => voice['id']?.toString() == _targetVoiceId)
                        ? _targetVoiceId
                        : null,
                    isExpanded: true,
                    decoration: const InputDecoration(labelText: 'Target voice'),
                    items: targetVoices.map((voice) {
                      final id = voice['id']?.toString() ?? '';
                      final isPrivate = voice['access'] == 'private' || voice['voice_id'] != null;
                      final label = (voice['name']?.toString() ?? 'Voice') +
                          (isPrivate ? ' · Private' : '');
                      return DropdownMenuItem(value: id, child: Text(label, overflow: TextOverflow.ellipsis));
                    }).toList(),
                    onChanged: (value) => setState(() => _targetVoiceId = value),
                  ),
                  const SizedBox(height: 12),
                  _FileChoice(
                    label: 'Choose source recording',
                    fileName: _conversionFile?.name,
                    onPressed: () async {
                      final file = await _pickAudio();
                      if (mounted && file != null) { setState(() => _conversionFile = file); }
                    },
                  ),
                  CheckboxListTile(
                    value: _conversionConsent,
                    onChanged: (value) => setState(() => _conversionConsent = value ?? false),
                    contentPadding: EdgeInsets.zero,
                    controlAffinity: ListTileControlAffinity.leading,
                    title: const Text('I have permission to use this recording and the selected target voice.'),
                  ),
                  SizedBox(
                    width: double.infinity,
                    child: FilledButton.icon(
                      onPressed: _converting || !_conversionConsent || _conversionFile == null || _targetVoiceId == null
                          ? null
                          : _convertVoice,
                      icon: _converting
                          ? const SizedBox(width: 18, height: 18, child: CircularProgressIndicator(strokeWidth: 2))
                          : const Icon(Icons.graphic_eq_rounded),
                      label: Text(_converting ? 'Converting voice…' : 'Convert voice'),
                    ),
                  ),
                  if (_convertedAudio != null) ...[
                    const SizedBox(height: 12),
                    Row(
                      children: [
                        const Icon(Icons.audio_file_rounded, color: AuraTheme.mint),
                        const SizedBox(width: 8),
                        const Expanded(child: Text('Converted MP3 ready')),
                        IconButton(
                          tooltip: 'Play converted voice',
                          onPressed: () => _player.play(BytesSource(_convertedAudio!)),
                          icon: const Icon(Icons.play_arrow_rounded),
                        ),
                        IconButton(
                          tooltip: 'Save converted voice',
                          onPressed: _saveConverted,
                          icon: const Icon(Icons.download_rounded),
                        ),
                      ],
                    ),
                  ],
                  if (selectedTarget.isEmpty)
                    Text('Load a public voice or create a private clone first.',
                      style: theme.textTheme.bodySmall?.copyWith(color: AuraTheme.muted)),
                ],
              ),
              const SizedBox(height: 14),
              _LabPanel(
                title: 'Watermark verification',
                subtitle: 'Check whether a clip contains a supported Cartesia Sonic watermark.',
                icon: Icons.verified_user_outlined,
                children: [
                  _FileChoice(
                    label: 'Choose audio to check',
                    fileName: _watermarkFile?.name,
                    onPressed: () async {
                      final file = await _pickAudio();
                      if (mounted && file != null) { setState(() => _watermarkFile = file); }
                    },
                  ),
                  CheckboxListTile(
                    value: _watermarkConsent,
                    onChanged: (value) => setState(() => _watermarkConsent = value ?? false),
                    contentPadding: EdgeInsets.zero,
                    controlAffinity: ListTileControlAffinity.leading,
                    title: const Text('I have the right to upload and analyze this audio.'),
                  ),
                  SizedBox(
                    width: double.infinity,
                    child: OutlinedButton.icon(
                      onPressed: _checkingWatermark || !_watermarkConsent || _watermarkFile == null
                          ? null
                          : _detectWatermark,
                      icon: _checkingWatermark
                          ? const SizedBox(width: 18, height: 18, child: CircularProgressIndicator(strokeWidth: 2))
                          : const Icon(Icons.fact_check_outlined),
                      label: Text(_checkingWatermark ? 'Checking watermark…' : 'Check watermark'),
                    ),
                  ),
                  if (_watermarkResult != null) ...[
                    const SizedBox(height: 10),
                    Text(
                      _watermarkResult!['detected'] == true
                          ? 'Cartesia watermark detected.'
                          : 'No supported Cartesia watermark detected.',
                      style: theme.textTheme.titleSmall?.copyWith(
                        color: _watermarkResult!['detected'] == true ? AuraTheme.mint : AuraTheme.violet,
                        fontWeight: FontWeight.w800,
                      ),
                    ),
                    Text(
                      'A negative result does not rule out audio generated by another provider or heavily edited audio.',
                      style: theme.textTheme.bodySmall?.copyWith(color: AuraTheme.muted, height: 1.45),
                    ),
                  ],
                ],
              ),
              const SizedBox(height: 14),
              _LabPanel(
                title: 'Pronunciation dictionary',
                subtitle: 'Add one entry per line using word = pronunciation. Dictionaries are private to your account.',
                icon: Icons.spellcheck_rounded,
                children: [
                  TextField(
                    controller: _dictionaryName,
                    decoration: const InputDecoration(labelText: 'Dictionary name'),
                  ),
                  const SizedBox(height: 10),
                  TextField(
                    controller: _dictionaryDescription,
                    decoration: const InputDecoration(labelText: 'Description (optional)'),
                  ),
                  const SizedBox(height: 10),
                  TextField(
                    controller: _dictionaryLines,
                    minLines: 4,
                    maxLines: 8,
                    decoration: const InputDecoration(
                      labelText: 'Pronunciation entries',
                      hintText: 'Aura = ˈɔːrə\nCartesia = kɑːrˈtiːziə',
                      alignLabelWithHint: true,
                    ),
                  ),
                  const SizedBox(height: 12),
                  SizedBox(
                    width: double.infinity,
                    child: FilledButton.tonalIcon(
                      onPressed: _creatingDictionary ? null : _createDictionary,
                      icon: _creatingDictionary
                          ? const SizedBox(width: 18, height: 18, child: CircularProgressIndicator(strokeWidth: 2))
                          : const Icon(Icons.add_rounded),
                      label: Text(_creatingDictionary ? 'Saving dictionary…' : 'Create dictionary'),
                    ),
                  ),
                  if (_dictionaries.isNotEmpty) ...[
                    const SizedBox(height: 18),
                    for (final dictionary in _dictionaries)
                      _VoiceRow(
                        title: dictionary['name']?.toString() ?? 'Dictionary',
                        subtitle: dictionary['description']?.toString() ?? '',
                        onDelete: () => _deleteDictionary(dictionary),
                      ),
                  ],
                ],
              ),
              const ProductionToolsSection(),
              if (_error != null) ...[
                const SizedBox(height: 14),
                _LabNotice(message: _error!, isError: true),
              ],
              if (_notice != null) ...[
                const SizedBox(height: 10),
                _LabNotice(message: _notice!, isError: false),
              ],
              const SizedBox(height: 12),
              Text(
                'Cloning and voice conversion require rights to the source voice. Cartesia usage limits and account credits apply. Watermark verification checks Cartesia watermarks only.',
                style: theme.textTheme.bodySmall?.copyWith(color: AuraTheme.muted, height: 1.5),
              ),
            ],
          ),
        ),
      ),
    );
  }

  Widget _languagePicker() => DropdownButtonFormField<String>(
        initialValue: _language,
        decoration: const InputDecoration(labelText: 'Voice language'),
        items: _languages.entries
            .map((entry) => DropdownMenuItem(value: entry.key, child: Text(entry.value)))
            .toList(),
        onChanged: _changeLanguage,
      );
}

class _LabPanel extends StatelessWidget {
  const _LabPanel({
    required this.title,
    required this.subtitle,
    required this.icon,
    required this.children,
  });

  final String title;
  final String subtitle;
  final IconData icon;
  final List<Widget> children;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Container(
      width: double.infinity,
      padding: const EdgeInsets.all(18),
      decoration: BoxDecoration(
        color: AuraTheme.panel,
        borderRadius: BorderRadius.circular(20),
        border: Border.all(color: Colors.white.withValues(alpha: 0.06)),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              Icon(icon, color: AuraTheme.mint),
              const SizedBox(width: 10),
              Expanded(child: Text(title, style: theme.textTheme.titleMedium?.copyWith(fontWeight: FontWeight.w800))),
            ],
          ),
          const SizedBox(height: 5),
          Text(subtitle, style: theme.textTheme.bodySmall?.copyWith(color: AuraTheme.muted, height: 1.45)),
          const SizedBox(height: 16),
          ...children,
        ],
      ),
    );
  }
}

class _FileChoice extends StatelessWidget {
  const _FileChoice({
    required this.label,
    required this.fileName,
    required this.onPressed,
  });

  final String label;
  final String? fileName;
  final VoidCallback onPressed;

  @override
  Widget build(BuildContext context) => OutlinedButton.icon(
        onPressed: onPressed,
        icon: const Icon(Icons.audio_file_outlined),
        label: Text(fileName == null ? label : '$label · $fileName', overflow: TextOverflow.ellipsis),
        style: OutlinedButton.styleFrom(
          alignment: Alignment.centerLeft,
          padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 15),
        ),
      );
}

class _VoiceRow extends StatelessWidget {
  const _VoiceRow({
    required this.title,
    required this.subtitle,
    required this.onDelete,
  });

  final String title;
  final String subtitle;
  final VoidCallback onDelete;

  @override
  Widget build(BuildContext context) => Container(
        margin: const EdgeInsets.only(bottom: 8),
        padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 8),
        decoration: BoxDecoration(
          color: AuraTheme.panelLight,
          borderRadius: BorderRadius.circular(12),
        ),
        child: Row(
          children: [
            const Icon(Icons.graphic_eq_rounded, size: 18, color: AuraTheme.mint),
            const SizedBox(width: 9),
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(title, style: Theme.of(context).textTheme.bodyMedium?.copyWith(fontWeight: FontWeight.w700)),
                  if (subtitle.isNotEmpty)
                    Text(subtitle, style: Theme.of(context).textTheme.bodySmall?.copyWith(color: AuraTheme.muted)),
                ],
              ),
            ),
            IconButton(
              tooltip: 'Delete',
              onPressed: onDelete,
              icon: const Icon(Icons.delete_outline_rounded, color: Colors.redAccent),
            ),
          ],
        ),
      );
}

class _LabNotice extends StatelessWidget {
  const _LabNotice({required this.message, required this.isError});
  final String message;
  final bool isError;

  @override
  Widget build(BuildContext context) => Container(
        width: double.infinity,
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
