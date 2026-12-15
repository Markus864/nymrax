import 'dart:async';

import 'package:flutter/material.dart';
import 'package:livekit_client/livekit_client.dart';

import '../api.dart';

enum _Phase { idle, connecting, live, stopping }

/// Starts a live avatar session on the server, joins its LiveKit room and shows
/// the avatar's video. The session is billed per minute by the avatar provider,
/// so every exit path (Stop button, closing the screen, a failed connect) asks
/// the server to stop it. The server also stops it on its own after a time cap.
class AvatarScreen extends StatefulWidget {
  const AvatarScreen({super.key, required this.api});

  final NymraxApi api;

  @override
  State<AvatarScreen> createState() => _AvatarScreenState();
}

class _AvatarScreenState extends State<AvatarScreen> {
  _Phase _phase = _Phase.idle;
  Room? _room;
  String? _sessionId;
  DateTime? _stopsAt;
  Timer? _ticker;
  String? _error;
  String? _note;
  Duration _left = Duration.zero;

  // ---- start
  Future<void> _start() async {
    setState(() {
      _phase = _Phase.connecting;
      _error = null;
      _note = null;
    });
    try {
      final r = await widget.api.startAvatar();
      if (r['ok'] != true) {
        throw ApiException(r['error']?.toString() ?? 'The server could not start an avatar session.');
      }
      final id = r['session_id'].toString();
      _sessionId = id; // remembered first, so any later failure can still stop it
      if (!mounted) {
        _stopDetached(id); // the screen was closed while the request was running
        return;
      }
      final stops = (r['stops_at'] as num?)?.toDouble();
      _stopsAt = stops == null ? null : DateTime.fromMillisecondsSinceEpoch((stops * 1000).round());

      if (r['demo'] == true) {
        _note = 'Demo session: the server is in demo mode, so there is no video or voice to join.';
      } else {
        final url = r['livekit_url']?.toString() ?? '';
        final token = r['token']?.toString() ?? '';
        if (url.isEmpty || token.isEmpty) {
          throw const ApiException('The server did not return a room address and token.');
        }
        final room = Room(roomOptions: const RoomOptions(adaptiveStream: true, dynacast: true));
        _room = room;
        room.addListener(_onRoomChanged);
        await room.connect(url, token);
        await room.localParticipant?.setMicrophoneEnabled(true);
        try {
          await AudioManager.instance.setSpeakerOutputPreferred(true);
        } catch (_) {
          // Not every device supports routing; the default output still works.
        }
      }
      if (!mounted) {
        final orphan = _room;
        _room = null;
        if (orphan != null) unawaited(_teardown(orphan));
        _stopDetached(id);
        return;
      }
      _startTicker();
      setState(() => _phase = _Phase.live);
    } on ApiException catch (e) {
      await _abort(e.message);
    } on FormatException catch (e) {
      await _abort(e.message);
    } catch (e) {
      await _abort('Could not join the avatar room: $e');
    }
  }

  /// Start failed part-way: tear everything down and stop the server session.
  Future<void> _abort(String message) async {
    await _stop();
    if (mounted) setState(() => _error = message);
  }

  void _onRoomChanged() {
    if (mounted) setState(() {});
  }

  void _startTicker() {
    _ticker?.cancel();
    _ticker = Timer.periodic(const Duration(seconds: 1), (_) {
      final stops = _stopsAt;
      if (stops == null || !mounted) return;
      final left = stops.difference(DateTime.now());
      setState(() => _left = left.isNegative ? Duration.zero : left);
      if (left.isNegative && _phase == _Phase.live) {
        _stop(); // the server has ended it by now; this just cleans up the phone side
      }
    });
  }

  // ---- stop
  Future<void> _stop() async {
    _ticker?.cancel();
    if (mounted) setState(() => _phase = _Phase.stopping);

    final room = _room;
    _room = null;
    if (room != null) {
      room.removeListener(_onRoomChanged);
      await _teardown(room);
    }

    final id = _sessionId;
    var stopped = true;
    if (id != null) {
      try {
        final r = await widget.api.stopAvatar(id);
        stopped = r['ok'] == true;
      } on ApiException {
        stopped = false;
      } on FormatException {
        stopped = false;
      }
    }
    if (!mounted) return;
    if (stopped) {
      setState(() {
        _sessionId = null;
        _stopsAt = null;
        _phase = _Phase.idle;
      });
    } else {
      // Keep the id so Stop can be tried again. The server cap still applies.
      setState(() {
        _phase = _Phase.live;
        _error = 'Could not confirm the session has stopped. Tap Stop to try again.';
      });
    }
  }

  static Future<void> _teardown(Room room) async {
    try {
      await room.disconnect();
      await room.dispose();
    } catch (_) {
      // Already closed; nothing more to do.
    }
  }

  @override
  void dispose() {
    _ticker?.cancel();
    final room = _room;
    if (room != null) {
      room.removeListener(_onRoomChanged);
      unawaited(_teardown(room));
    }
    final id = _sessionId;
    if (id != null) _stopDetached(id);
    super.dispose();
  }

  /// Ask the server to stop a session without needing this screen. The shared
  /// client may already be closed, so this uses a short-lived one.
  void _stopDetached(String id) {
    final api = NymraxApi(widget.api.settings);
    api.stopAvatar(id).whenComplete(api.close).ignore();
  }

  // ---- view
  VideoTrack? _avatarVideo() {
    final room = _room;
    if (room == null) return null;
    for (final participant in room.remoteParticipants.values) {
      for (final pub in participant.videoTrackPublications) {
        final track = pub.track;
        if (pub.subscribed && !pub.muted && track != null) return track;
      }
    }
    return null;
  }

  String _clock(Duration d) {
    final m = d.inMinutes.toString().padLeft(2, '0');
    final s = (d.inSeconds % 60).toString().padLeft(2, '0');
    return '$m:$s';
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final video = _avatarVideo();
    final live = _phase == _Phase.live;
    final busy = _phase == _Phase.connecting || _phase == _Phase.stopping;
    return Padding(
      padding: const EdgeInsets.all(16),
      child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
        Text('Avatar', style: theme.textTheme.headlineSmall),
        const SizedBox(height: 12),
        Expanded(
          child: ClipRRect(
            borderRadius: BorderRadius.circular(16),
            child: ColoredBox(
              color: theme.colorScheme.surfaceContainerHighest,
              child: video != null
                  ? VideoTrackRenderer(video)
                  : Center(
                      child: Padding(
                        padding: const EdgeInsets.all(24),
                        child: Text(
                          switch (_phase) {
                            _Phase.idle => 'Talk to your avatar. Sessions are billed per minute by the avatar '
                                'provider and stop by themselves after the time limit set on the server.',
                            _Phase.connecting => 'Starting the session...',
                            _Phase.live => _note ?? 'Waiting for the avatar video...',
                            _Phase.stopping => 'Stopping...',
                          },
                          textAlign: TextAlign.center,
                        ),
                      ),
                    ),
            ),
          ),
        ),
        const SizedBox(height: 12),
        if (live && _stopsAt != null)
          Text('Time left: ${_clock(_left)}', textAlign: TextAlign.center, style: theme.textTheme.titleMedium),
        if (_error != null)
          Padding(
            padding: const EdgeInsets.only(top: 8),
            child: Text(_error!, style: TextStyle(color: theme.colorScheme.error), textAlign: TextAlign.center),
          ),
        const SizedBox(height: 12),
        if ((_sessionId == null && _phase == _Phase.idle) || _phase == _Phase.connecting)
          FilledButton.icon(
            onPressed: busy ? null : _start,
            icon: const Icon(Icons.record_voice_over),
            label: const Text('Talk to avatar'),
          )
        else
          FilledButton.icon(
            style: FilledButton.styleFrom(backgroundColor: theme.colorScheme.error),
            onPressed: _phase == _Phase.stopping ? null : _stop,
            icon: const Icon(Icons.stop_circle_outlined),
            label: const Text('Stop'),
          ),
      ]),
    );
  }
}
