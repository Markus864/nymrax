import 'package:flutter/material.dart';
import 'package:flutter_tts/flutter_tts.dart';
import 'package:speech_to_text/speech_to_text.dart';

import '../api.dart';

class _Message {
  const _Message(this.text, {required this.mine, this.error = false});

  final String text;
  final bool mine;
  final bool error;
}

class ChatScreen extends StatefulWidget {
  const ChatScreen({super.key, required this.api});

  final NymraxApi api;

  @override
  State<ChatScreen> createState() => _ChatScreenState();
}

class _ChatScreenState extends State<ChatScreen> {
  final _input = TextEditingController();
  final _scroll = ScrollController();
  final _messages = <_Message>[];
  final _speech = SpeechToText();
  final _tts = FlutterTts();
  // One session id keeps the conversation together on the server.
  final _session = 'phone-${DateTime.now().millisecondsSinceEpoch}';

  bool _sending = false;
  bool _speechReady = false;
  bool _listening = false;
  bool _speakReplies = false;

  @override
  void dispose() {
    _speech.cancel();
    _tts.stop();
    _input.dispose();
    _scroll.dispose();
    super.dispose();
  }

  Future<void> _send(String raw) async {
    final text = raw.trim();
    if (text.isEmpty || _sending) return;
    setState(() {
      _messages.add(_Message(text, mine: true));
      _sending = true;
      _input.clear();
    });
    _scrollDown();
    try {
      final answer = await widget.api.ask(text, session: _session);
      final shown = answer.isEmpty ? '(no answer)' : answer;
      if (!mounted) return;
      setState(() => _messages.add(_Message(shown, mine: false)));
      if (_speakReplies && answer.isNotEmpty) {
        await _tts.stop();
        await _tts.speak(answer);
      }
    } on ApiException catch (e) {
      if (mounted) setState(() => _messages.add(_Message(e.message, mine: false, error: true)));
    } on FormatException catch (e) {
      if (mounted) setState(() => _messages.add(_Message(e.message, mine: false, error: true)));
    } finally {
      if (mounted) setState(() => _sending = false);
      _scrollDown();
    }
  }

  void _scrollDown() {
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (_scroll.hasClients) {
        _scroll.animateTo(_scroll.position.maxScrollExtent,
            duration: const Duration(milliseconds: 200), curve: Curves.easeOut);
      }
    });
  }

  // ---- push to talk: hold the mic button, release to send.
  Future<void> _startListening() async {
    if (_sending) return;
    if (!_speechReady) {
      _speechReady = await _speech.initialize(
        onError: (_) {
          if (mounted) setState(() => _listening = false);
        },
      );
    }
    if (!_speechReady) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(const SnackBar(
            content: Text('Speech recognition is not available. Allow the microphone and try again.')));
      }
      return;
    }
    await _tts.stop();
    setState(() => _listening = true);
    await _speech.listen(
      onResult: (result) {
        if (mounted) setState(() => _input.text = result.recognizedWords);
      },
    );
  }

  Future<void> _stopListening() async {
    if (!_listening) return;
    await _speech.stop();
    if (!mounted) return;
    setState(() => _listening = false);
    // Give the recognizer a moment to deliver its last words.
    await Future<void>.delayed(const Duration(milliseconds: 350));
    if (mounted) await _send(_input.text);
  }

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    return Column(
      children: [
        Padding(
          padding: const EdgeInsets.fromLTRB(16, 8, 8, 0),
          child: Row(children: [
            Text('Chat', style: Theme.of(context).textTheme.headlineSmall),
            const Spacer(),
            const Text('Speak replies'),
            Switch(
              value: _speakReplies,
              onChanged: (v) {
                setState(() => _speakReplies = v);
                if (!v) _tts.stop();
              },
            ),
          ]),
        ),
        Expanded(
          child: _messages.isEmpty
              ? const Center(child: Text('Ask anything. Hold the mic button to talk.'))
              : ListView.builder(
                  controller: _scroll,
                  padding: const EdgeInsets.all(12),
                  itemCount: _messages.length + (_sending ? 1 : 0),
                  itemBuilder: (context, i) {
                    if (i == _messages.length) {
                      return const Align(
                          alignment: Alignment.centerLeft,
                          child: Padding(
                              padding: EdgeInsets.all(8),
                              child: SizedBox(width: 20, height: 20, child: CircularProgressIndicator(strokeWidth: 2))));
                    }
                    final m = _messages[i];
                    return Align(
                      alignment: m.mine ? Alignment.centerRight : Alignment.centerLeft,
                      child: Container(
                        margin: const EdgeInsets.symmetric(vertical: 4),
                        padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 8),
                        constraints: BoxConstraints(maxWidth: MediaQuery.sizeOf(context).width * 0.82),
                        decoration: BoxDecoration(
                          color: m.error
                              ? scheme.errorContainer
                              : m.mine
                                  ? scheme.primaryContainer
                                  : scheme.surfaceContainerHighest,
                          borderRadius: BorderRadius.circular(14),
                        ),
                        child: SelectableText(m.text),
                      ),
                    );
                  },
                ),
        ),
        Padding(
          padding: const EdgeInsets.all(8),
          child: Row(children: [
            Expanded(
              child: TextField(
                controller: _input,
                minLines: 1,
                maxLines: 4,
                textInputAction: TextInputAction.send,
                onSubmitted: _send,
                decoration: InputDecoration(
                    hintText: _listening ? 'Listening...' : 'Message',
                    border: const OutlineInputBorder()),
              ),
            ),
            const SizedBox(width: 8),
            GestureDetector(
              onLongPressStart: (_) => _startListening(),
              onLongPressEnd: (_) => _stopListening(),
              child: CircleAvatar(
                radius: 24,
                backgroundColor: _listening ? scheme.error : scheme.secondaryContainer,
                child: Icon(Icons.mic, color: _listening ? scheme.onError : scheme.onSecondaryContainer),
              ),
            ),
            IconButton(
              tooltip: 'Send',
              onPressed: _sending ? null : () => _send(_input.text),
              icon: const Icon(Icons.send),
            ),
          ]),
        ),
      ],
    );
  }
}
