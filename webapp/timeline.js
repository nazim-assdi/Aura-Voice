(() => {
  'use strict';

  const $ = (id) => document.getElementById(id);
  const TRACKS = [
    { name: 'VIDEO 1', type: 'video' },
    { name: 'VIDEO 2', type: 'video' },
    { name: 'VIDEO 3', type: 'video' },
    { name: 'AUDIO 1', type: 'audio' },
    { name: 'AUDIO 2', type: 'audio' },
    { name: 'AUDIO 3', type: 'audio' },
  ];
  let PX_PER_SECOND = 64;
  const LANE_HEIGHT = 76;
  const state = {
    clips: [],
    selectedId: null,
    nextId: 1,
    playhead: 0,
    duration: 60,
    playing: false,
    recording: false,
    raf: 0,
    audioContext: null,
    audioSources: [],
    startContextTime: 0,
    startTimelineTime: 0,
    recorder: null,
    chunks: [],
    videoElements: [],
  };

  function notice(message, error) {
    const node = $('timelineNotice');
    if (!node) return;
    node.textContent = message;
    node.classList.toggle('error', !!error);
    node.classList.toggle('success', !error && !!message);
  }

  function mmss(seconds) {
    const safe = Math.max(0, Number(seconds) || 0);
    const minutes = Math.floor(safe / 60);
    const secs = Math.floor(safe % 60);
    const millis = Math.floor((safe - Math.floor(safe)) * 1000);
    return String(minutes).padStart(2, '0') + ':' +
      String(secs).padStart(2, '0') + '.' + String(millis).padStart(3, '0');
  }

  function getSelected() {
    return state.clips.find((clip) => clip.id === state.selectedId) || null;
  }

  function setSelected(id) {
    state.selectedId = id;
    renderClips();
    updateInspector();
  }

  function clipEnd(clip) {
    return clip.start + (clip.sourceEnd - clip.sourceStart);
  }

  function findAppendStart(track) {
    return state.clips
      .filter((clip) => clip.track === track)
      .reduce((end, clip) => Math.max(end, clipEnd(clip)), 0);
  }

  function refreshDuration() {
    state.duration = Math.max(30, ...state.clips.map(clipEnd)) + 8;
    const width = Math.ceil(state.duration * PX_PER_SECOND);
    $('timelineStage').style.width = width + 'px';
    $('timelineRuler').style.width = width + 'px';
    $('timelineLanes').style.width = width + 'px';
    $('timelineMediaCount').textContent = state.clips.length + ' clip' + (state.clips.length === 1 ? '' : 's') +
      ' · ' + Math.round(state.duration) + ' s timeline';
    renderRuler();
    updatePlayhead();
  }

  function renderRuler() {
    const ruler = $('timelineRuler');
    ruler.innerHTML = '';
    const end = Math.ceil(state.duration / 5) * 5;
    for (let second = 0; second <= end; second += 5) {
      const mark = document.createElement('div');
      mark.className = 'timeline-ruler-mark';
      mark.style.left = (second * PX_PER_SECOND) + 'px';
      mark.textContent = mmss(second).slice(0, 5);
      ruler.append(mark);
    }
  }

  function renderClips() {
    document.querySelectorAll('.timeline-clip').forEach((node) => node.remove());
    for (const clip of state.clips) {
      const lane = document.querySelector('.timeline-lane[data-track="' + clip.track + '"]');
      if (!lane) continue;
      const card = document.createElement('div');
      card.className = 'timeline-clip ' + clip.type + (clip.id === state.selectedId ? ' selected' : '');
      card.dataset.id = clip.id;
      card.style.left = (clip.start * PX_PER_SECOND) + 'px';
      card.style.width = Math.max(30, (clipEnd(clip) - clip.start) * PX_PER_SECOND) + 'px';
      card.title = clip.name + ' · ' + mmss(clipEnd(clip) - clip.start);
      const left = document.createElement('span');
      left.className = 'timeline-trim trim-left';
      left.setAttribute('aria-label', 'Trim clip start');
      const label = document.createElement('span');
      label.className = 'timeline-clip-label';
      label.textContent = clip.name;
      const detail = document.createElement('small');
      detail.textContent = mmss(clipEnd(clip) - clip.start);
      const waveform = document.createElement('canvas');
      waveform.className = 'timeline-waveform';
      waveform.width = Math.max(64, Math.min(720, Math.floor(clipEnd(clip) - clip.start) * 18));
      waveform.height = 24;
      const right = document.createElement('span');
      right.className = 'timeline-trim trim-right';
      right.setAttribute('aria-label', 'Trim clip end');
      card.append(left, label);
      if (clip.type === 'audio') card.append(waveform);
      card.append(detail, right);
      card.addEventListener('click', (event) => {
        event.stopPropagation();
        setSelected(clip.id);
      });
      card.addEventListener('pointerdown', (event) => beginClipGesture(event, clip.id));
      lane.append(card);
      if (clip.type === 'audio') {
        audioBufferFor(clip).then((buffer) => drawWaveform(waveform, buffer, clip)).catch(() => {});
      }
    }
    refreshDuration();
  }

  function updateInspector() {
    const clip = getSelected();
    if (!clip) {
      $('timelineTrackSelect').value = '0';
      $('timelineGain').value = '1';
      $('timelineGainValue').textContent = '100%';
      $('timelineOpacity').value = '1';
      $('timelineOpacityValue').textContent = '100%';
      $('timelineMute').checked = false;
      return;
    }
    $('timelineTrackSelect').value = String(clip.track);
    $('timelineGain').value = String(clip.gain);
    $('timelineGainValue').textContent = Math.round(clip.gain * 100) + '%';
    $('timelineOpacity').value = String(clip.opacity);
    $('timelineOpacityValue').textContent = Math.round(clip.opacity * 100) + '%';
    $('timelineMute').checked = clip.muted;
    $('timelineFadeIn').value = String(clip.fadeIn);
    $('timelineFadeInValue').textContent = clip.fadeIn.toFixed(1) + ' s';
    $('timelineFadeOut').value = String(clip.fadeOut);
    $('timelineFadeOutValue').textContent = clip.fadeOut.toFixed(1) + ' s';
  }

  function updatePlayhead() {
    $('timelinePlayhead').style.left = (state.playhead * PX_PER_SECOND) + 'px';
    $('timelineTimeDisplay').textContent = mmss(state.playhead);
  }

  function updatePlayheadFromPointer(event) {
    const bounds = $('timelineStage').getBoundingClientRect();
    const position = (event.clientX - bounds.left + $('timelineScroller').scrollLeft) / PX_PER_SECOND;
    state.playhead = Math.max(0, Math.min(state.duration, position));
    updatePlayhead();
    drawPreview();
  }

  function beginClipGesture(event, clipId) {
    const clip = state.clips.find((item) => item.id === clipId);
    if (!clip) return;
    event.preventDefault();
    event.stopPropagation();
    setSelected(clipId);
    const card = event.currentTarget;
    const trimLeft = event.target.classList.contains('trim-left');
    const trimRight = event.target.classList.contains('trim-right');
    const mode = trimLeft ? 'trim-left' : trimRight ? 'trim-right' : 'move';
    const startX = event.clientX;
    const startY = event.clientY;
    const original = {
      start: clip.start,
      sourceStart: clip.sourceStart,
      sourceEnd: clip.sourceEnd,
      track: clip.track,
    };

    function onMove(moveEvent) {
      const seconds = (moveEvent.clientX - startX) / PX_PER_SECOND;
      if (mode === 'move') {
        clip.start = Math.max(0, original.start + seconds);
        const laneIndex = Math.floor(
          (moveEvent.clientY - $('timelineLanes').getBoundingClientRect().top +
            $('timelineScroller').scrollTop) / LANE_HEIGHT
        );
        if (laneIndex >= 0 && laneIndex < TRACKS.length) {
          if (clip.type === TRACKS[laneIndex].type) clip.track = laneIndex;
        } else {
          clip.track = original.track;
        }
      } else if (mode === 'trim-left') {
        const delta = Math.min(seconds, (original.sourceEnd - original.sourceStart) - 0.2);
        const next = Math.max(original.start - original.sourceStart, original.start + delta);
        clip.start = next;
        clip.sourceStart = Math.max(0, original.sourceStart + (next - original.start));
      } else {
        clip.sourceEnd = Math.min(
          clip.sourceDuration,
          Math.max(original.sourceStart + 0.2, original.sourceEnd + seconds)
        );
      }
      card.style.left = (clip.start * PX_PER_SECOND) + 'px';
      card.style.width = Math.max(30, (clipEnd(clip) - clip.start) * PX_PER_SECOND) + 'px';
      card.classList.add('dragging');
    }

    function onUp() {
      document.removeEventListener('pointermove', onMove);
      document.removeEventListener('pointerup', onUp);
      card.classList.remove('dragging');
      renderClips();
      setSelected(clipId);
      notice(mode === 'move' ? 'Clip repositioned.' : 'Clip trim updated.');
    }
    document.addEventListener('pointermove', onMove);
    document.addEventListener('pointerup', onUp, { once: true });
  }

  async function mediaDuration(file, url, type) {
    return new Promise((resolve, reject) => {
      const element = document.createElement(type === 'video' ? 'video' : 'audio');
      element.preload = 'metadata';
      element.muted = true;
      element.src = url;
      const cleanup = () => {
        element.removeAttribute('src');
        element.load();
      };
      element.onloadedmetadata = () => {
        const duration = Number(element.duration);
        cleanup();
        if (!Number.isFinite(duration) || duration <= 0) reject(new Error('Could not read media duration for ' + file.name));
        else resolve(duration);
      };
      element.onerror = () => {
        cleanup();
        reject(new Error('This media file could not be decoded: ' + file.name));
      };
    });
  }

  async function importFiles(files) {
    if (!files || !files.length) return;
    stopTimeline();
    let imported = 0;
    for (const file of files) {
      const type = file.type.startsWith('video/') ? 'video' :
        file.type.startsWith('audio/') ? 'audio' : null;
      if (!type) continue;
      if (type === 'video' && !file.type.includes('mp4') && !file.name.toLowerCase().endsWith('.mp4')) {
        notice('Video import currently supports MP4 files. Skipped ' + file.name, true);
        continue;
      }
      const url = URL.createObjectURL(file);
      try {
        const duration = await mediaDuration(file, url, type);
        const track = type === 'video' ? 0 : 3;
        const start = findAppendStart(track);
        const clip = {
          id: 'clip-' + state.nextId++,
          file, url, name: file.name,
          type, track, start,
          sourceStart: 0, sourceEnd: duration, sourceDuration: duration,
          gain: 1, opacity: 1, muted: false,
          buffer: null, video: null,
        };
        if (type === 'video') {
          const video = document.createElement('video');
          video.src = url;
          video.preload = 'auto';
          video.muted = true;
          video.playsInline = true;
          video.addEventListener('loadedmetadata', drawPreview, { once: true });
          clip.video = video;
        }
        state.clips.push(clip);
        imported++;
      } catch (error) {
        URL.revokeObjectURL(url);
        notice(error.message || 'Could not import file.', true);
      }
    }
    if (imported) {
      state.selectedId = state.clips[state.clips.length - 1].id;
      renderClips();
      updateInspector();
      notice(imported + ' media file' + (imported === 1 ? '' : 's') + ' imported locally.');
    }
  }


  function drawWaveform(canvas, buffer, clip) {
    const context = canvas.getContext('2d');
    const channel = buffer.getChannelData(0);
    const width = canvas.width;
    const height = canvas.height;
    const center = height / 2;
    const samplesPerPixel = Math.max(1, Math.floor(channel.length / width));
    context.clearRect(0, 0, width, height);
    context.strokeStyle = '#8cf2d3';
    context.globalAlpha = 0.72;
    context.lineWidth = 1;
    context.beginPath();
    for (let x = 0; x < width; x++) {
      const begin = x * samplesPerPixel;
      const end = Math.min(channel.length, begin + samplesPerPixel);
      let peak = 0;
      for (let i = begin; i < end; i++) peak = Math.max(peak, Math.abs(channel[i]));
      const amplitude = Math.max(1, peak * center * 0.92 * clip.gain);
      context.moveTo(x + 0.5, center - amplitude);
      context.lineTo(x + 0.5, center + amplitude);
    }
    context.stroke();
    context.globalAlpha = 1;
  }

  async function audioBufferFor(clip) {
    if (clip.buffer) return clip.buffer;
    if (!state.audioContext) state.audioContext = new (window.AudioContext || window.webkitAudioContext)();
    const bytes = await clip.file.arrayBuffer();
    clip.buffer = await state.audioContext.decodeAudioData(bytes.slice(0));
    return clip.buffer;
  }

  async function stopTimeline() {
    state.playing = false;
    if (state.raf) cancelAnimationFrame(state.raf);
    state.raf = 0;
    for (const source of state.audioSources) {
      try { source.stop(); } catch (_) {}
      try { source.disconnect(); } catch (_) {}
    }
    state.audioSources = [];
    for (const clip of state.clips) {
      if (clip.video && !clip.video.paused) clip.video.pause();
    }
    $('timelinePlay').textContent = '▶ Play';
    drawPreview();
  }

  async function scheduleAudio(fromTime, output) {
    if (!state.audioContext) state.audioContext = new (window.AudioContext || window.webkitAudioContext)();
    const context = state.audioContext;
    const startAt = context.currentTime + 0.08;
    const sources = [];
    for (const clip of state.clips.filter((item) => item.type === 'audio' && !item.muted)) {
      const from = Math.max(fromTime, clip.start);
      const to = clipEnd(clip);
      if (to <= from) continue;
      const buffer = await audioBufferFor(clip);
      const source = context.createBufferSource();
      const gain = context.createGain();
      source.buffer = buffer;
      const offset = clip.sourceStart + (from - clip.start);
      const duration = to - from;
      const scheduledAt = startAt + (from - fromTime);
      const fadeIn = Math.min(clip.fadeIn, duration / 2);
      const fadeOut = Math.min(clip.fadeOut, duration / 2);
      gain.gain.setValueAtTime(fadeIn > 0 ? 0 : clip.gain, scheduledAt);
      if (fadeIn > 0) gain.gain.linearRampToValueAtTime(clip.gain, scheduledAt + fadeIn);
      if (fadeOut > 0) {
        gain.gain.setValueAtTime(clip.gain, scheduledAt + duration - fadeOut);
        gain.gain.linearRampToValueAtTime(0, scheduledAt + duration);
      }
      source.connect(gain);
      gain.connect(output);
      source.start(scheduledAt, offset, duration);
      sources.push(source);
    }
    state.audioSources = sources;
    return startAt;
  }

  async function playTimeline() {
    if (!state.clips.length) {
      notice('Import at least one audio or video clip first.', true);
      return;
    }
    if (state.playing) {
      await stopTimeline();
      return;
    }
    if (!state.audioContext) state.audioContext = new (window.AudioContext || window.webkitAudioContext)();
    await state.audioContext.resume();
    await scheduleAudio(state.playhead, state.audioContext.destination);
    state.startContextTime = state.audioContext.currentTime;
    state.startTimelineTime = state.playhead;
    state.playing = true;
    $('timelinePlay').textContent = 'Ⅱ Pause';
    startVideoPreview();
    tick();
  }

  function startVideoPreview() {
    for (const clip of state.clips.filter((item) => item.type === 'video')) {
      const video = clip.video;
      if (!video) continue;
      const t = state.playhead;
      if (t >= clip.start && t < clipEnd(clip)) {
        const expected = clip.sourceStart + (t - clip.start);
        if (Math.abs(video.currentTime - expected) > 0.3) video.currentTime = expected;
        video.play().catch(() => {});
      } else {
        video.pause();
      }
    }
  }

  function tick() {
    if (!state.playing) return;
    state.playhead = state.startTimelineTime + (state.audioContext.currentTime - state.startContextTime);
    if (state.playhead >= state.duration) {
      stopTimeline();
      state.playhead = 0;
      updatePlayhead();
      return;
    }
    updatePlayhead();
    startVideoPreview();
    drawPreview();
    state.raf = requestAnimationFrame(tick);
  }

  function drawPreview() {
    const canvas = $('timelinePreview');
    if (!canvas) return;
    const ctx = canvas.getContext('2d');
    ctx.fillStyle = '#07111d';
    ctx.fillRect(0, 0, canvas.width, canvas.height);
    const clips = state.clips
      .filter((clip) => clip.type === 'video' && state.playhead >= clip.start && state.playhead < clipEnd(clip))
      .sort((a, b) => a.track - b.track);
    let drawn = false;
    for (const clip of clips) {
      const video = clip.video;
      if (!video || video.readyState < 2) continue;
      const expected = clip.sourceStart + (state.playhead - clip.start);
      if (Math.abs(video.currentTime - expected) > 0.18 && video.paused) video.currentTime = expected;
      ctx.globalAlpha = clip.opacity;
      try {
        const scale = Math.min(canvas.width / video.videoWidth, canvas.height / video.videoHeight);
        const width = video.videoWidth * scale;
        const height = video.videoHeight * scale;
        ctx.drawImage(video, (canvas.width - width) / 2, (canvas.height - height) / 2, width, height);
        drawn = true;
      } catch (_) {}
    }
    ctx.globalAlpha = 1;
    if (!drawn) {
      ctx.fillStyle = '#93a5b8';
      ctx.font = '14px Inter, sans-serif';
      ctx.textAlign = 'center';
      ctx.fillText('Video preview appears at the playhead', canvas.width / 2, canvas.height / 2);
    }
  }

  function splitSelected() {
    const clip = getSelected();
    if (!clip) {
      notice('Select a clip before splitting.', true);
      return;
    }
    if (state.playhead <= clip.start + 0.08 || state.playhead >= clipEnd(clip) - 0.08) {
      notice('Move the playhead inside the selected clip to split it.', true);
      return;
    }
    const sourceSplit = clip.sourceStart + (state.playhead - clip.start);
    const right = {
      ...clip,
      id: 'clip-' + state.nextId++,
      name: clip.name + ' · split',
      start: state.playhead,
      sourceStart: sourceSplit,
      video: clip.type === 'video' ? createVideo(clip.url) : null,
      buffer: clip.buffer,
    };
    clip.sourceEnd = sourceSplit;
    state.clips.push(right);
    state.selectedId = right.id;
    renderClips();
    updateInspector();
    notice('Clip split at ' + mmss(state.playhead) + '.');
  }

  function createVideo(url) {
    const video = document.createElement('video');
    video.src = url;
    video.preload = 'auto';
    video.muted = true;
    video.playsInline = true;
    return video;
  }

  function deleteSelected() {
    const clip = getSelected();
    if (!clip) {
      notice('Select a clip to delete.', true);
      return;
    }
    state.clips = state.clips.filter((item) => item.id !== clip.id);
    if (!state.clips.some((item) => item.url === clip.url)) URL.revokeObjectURL(clip.url);
    state.selectedId = null;
    renderClips();
    updateInspector();
    drawPreview();
    notice('Selected clip deleted.');
  }

  async function exportTimeline() {
    if (!state.clips.length) {
      notice('Import media before exporting.', true);
      return;
    }
    if (!window.MediaRecorder || !HTMLCanvasElement.prototype.captureStream) {
      notice('This browser does not support local WebM recording.', true);
      return;
    }
    await stopTimeline();
    try {
      if (!state.audioContext) state.audioContext = new (window.AudioContext || window.webkitAudioContext)();
      await state.audioContext.resume();
      const canvas = $('timelinePreview');
      const stream = canvas.captureStream(30);
      const destination = state.audioContext.createMediaStreamDestination();
      await scheduleAudio(0, destination);
      destination.stream.getAudioTracks().forEach((track) => stream.addTrack(track));
      const mime = MediaRecorder.isTypeSupported('video/webm;codecs=vp9,opus')
        ? 'video/webm;codecs=vp9,opus'
        : 'video/webm';
      const recorder = new MediaRecorder(stream, { mimeType: mime });
      const chunks = [];
      recorder.ondataavailable = (event) => { if (event.data.size) chunks.push(event.data); };
      const finished = new Promise((resolve, reject) => {
        recorder.onstop = resolve;
        recorder.onerror = (event) => reject(event.error || new Error('WebM export failed.'));
      });
      state.playhead = 0;
      state.startTimelineTime = 0;
      state.startContextTime = state.audioContext.currentTime;
      state.playing = true;
      startVideoPreview();
      const renderExport = () => {
        if (!state.playing) return;
        state.playhead = state.audioContext.currentTime - state.startContextTime;
        startVideoPreview();
        drawPreview();
        updatePlayhead();
        if (state.playhead < state.duration) state.raf = requestAnimationFrame(renderExport);
      };
      recorder.start(250);
      renderExport();
      await new Promise((resolve) => setTimeout(resolve, (state.duration + 0.35) * 1000));
      state.playing = false;
      if (state.raf) cancelAnimationFrame(state.raf);
      recorder.stop();
      await finished;
      for (const track of stream.getTracks()) track.stop();
      for (const track of destination.stream.getTracks()) track.stop();
      const blob = new Blob(chunks, { type: 'video/webm' });
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement('a');
      anchor.href = url;
      anchor.download = 'aura-multitrack-master.webm';
      anchor.click();
      URL.revokeObjectURL(url);
      state.playhead = 0;
      updatePlayhead();
      await stopTimeline();
      notice('WebM video with mixed audio exported locally.');
    } catch (error) {
      await stopTimeline();
      notice(error.message || 'Could not export timeline.', true);
    }
  }

  function bindTimelineEvents() {
    if (!$('timelineStage')) return;
    $('timelineImport').addEventListener('click', () => $('timelineFiles').click());
    $('timelineFiles').addEventListener('change', async (event) => {
      await importFiles(Array.from(event.target.files || []));
      event.target.value = '';
    });
    $('timelinePlay').addEventListener('click', playTimeline);
    $('timelineStop').addEventListener('click', stopTimeline);
    $('timelineSplit').addEventListener('click', splitSelected);
    $('timelineDelete').addEventListener('click', deleteSelected);
    $('timelineExport').addEventListener('click', exportTimeline);
    $('timelineStage').addEventListener('click', (event) => {
      if (event.target.closest('.timeline-clip')) return;
      updatePlayheadFromPointer(event);
    });
    $('timelineRuler').addEventListener('click', updatePlayheadFromPointer);
    $('timelineTrackSelect').addEventListener('change', (event) => {
      const clip = getSelected();
      if (!clip) return;
      const target = Number(event.target.value);
      if (TRACKS[target].type !== clip.type) {
        notice('Audio and video clips must stay on matching track types.', true);
        updateInspector();
        return;
      }
      clip.track = target;
      renderClips();
    });
    $('timelineFadeIn').addEventListener('input', (event) => {
      const clip = getSelected();
      if (!clip) return;
      clip.fadeIn = Number(event.target.value);
      $('timelineFadeInValue').textContent = clip.fadeIn.toFixed(1) + ' s';
    });
    $('timelineFadeOut').addEventListener('input', (event) => {
      const clip = getSelected();
      if (!clip) return;
      clip.fadeOut = Number(event.target.value);
      $('timelineFadeOutValue').textContent = clip.fadeOut.toFixed(1) + ' s';
    });
    $('timelineZoom').addEventListener('input', (event) => {
      PX_PER_SECOND = Number(event.target.value);
      $('timelineZoomValue').textContent = PX_PER_SECOND + ' px/s';
      renderClips();
    });
    $('timelineGain').addEventListener('input', (event) => {
      const clip = getSelected();
      if (!clip) return;
      clip.gain = Number(event.target.value);
      updateInspector();
    });
    $('timelineOpacity').addEventListener('input', (event) => {
      const clip = getSelected();
      if (!clip) return;
      clip.opacity = Number(event.target.value);
      updateInspector();
      drawPreview();
    });
    $('timelineMute').addEventListener('change', (event) => {
      const clip = getSelected();
      if (!clip) return;
      clip.muted = event.target.checked;
    });
    $('timelineSetPlayhead').addEventListener('click', () => {
      const clip = getSelected();
      if (!clip) return;
      state.playhead = clip.start;
      updatePlayhead();
      drawPreview();
    });
    $('timelineLanes').addEventListener('click', (event) => {
      const lane = event.target.closest('.timeline-lane');
      if (!lane) return;
      const clip = state.clips.find((item) => item.track === Number(lane.dataset.track));
      if (clip) setSelected(clip.id);
    });
    window.addEventListener('beforeunload', () => {
      for (const clip of state.clips) URL.revokeObjectURL(clip.url);
      if (state.audioContext) state.audioContext.close();
    });
  }

  document.addEventListener('DOMContentLoaded', bindTimelineEvents);
})();
