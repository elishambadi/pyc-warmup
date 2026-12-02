from urllib import request
from django.shortcuts import render, redirect, get_object_or_404
from .models import Song, MP3File, Note, Reference, LyricLine, LyricTimestamp, YouTubeTimestamp, SongLike, LyricLineComment, Section, Comment, CommentLike, VoiceNote, VoiceNoteRequest, Composer, SongComposerContribution, ScoreSheet, SongRequest, Playlist, PlaylistItem
from .youtube import extract_youtube_id
from .forms import SongForm, MP3FileForm, NoteForm, ReferenceForm, VoiceNoteForm, VoiceNoteRequestForm, ScoreSheetForm, SongRequestForm
from .discord import send_song_request
from .utils import generate_lyric_lines
from django.http import JsonResponse, HttpResponse, Http404
from django.contrib import messages
from django.views.decorators.http import require_http_methods
from django.contrib.auth.decorators import login_required, user_passes_test

def is_trainer(user):
    return bool(user.is_staff or user.groups.filter(name="Trainers").exists())

trainer_required = user_passes_test(is_trainer)

from django.utils import timezone
from django.urls import reverse
from django.db import transaction
from django.db.models import Count, Q, F, Max
from blog.models import BlogPost

import json, math, re, os, uuid
import logging

from bs4 import BeautifulSoup

logger = logging.getLogger(__name__)

def custom_404(request, exception=None):
    return render(request, "404.html", status=404)

def home(request):
    latest_songs = Song.objects.order_by('-created_at')
    latest_voicenote_request = VoiceNoteRequest.objects.filter(deadline__gt=timezone.now()).order_by('-deadline').first()
    is_trainer = request.user.groups.filter(name="Trainers").exists() if request.user.is_authenticated else False
    return render(request, "songs/index.html", {
        'latest_songs': latest_songs,
        'latest_voicenote_request': latest_voicenote_request,
        'is_trainer': is_trainer
    })


def landing(request):
    latest_songs = Song.objects.order_by('-created_at')[:6]
    latest_posts = BlogPost.objects.filter(published=True)[:3]
    return render(request, 'songs/landing.html', {
        'latest_songs': latest_songs,
        'latest_posts': latest_posts,
    })

def song_detail(request, slug):
    song = get_object_or_404(Song, slug=slug)
    composer_links = list(song.composer_links.select_related('composer').all())
    
    # Track page views with 5-minute cooldown per device
    device_id = request.COOKIES.get('device_id')
    if not device_id:
        import uuid
        device_id = str(uuid.uuid4())
    
    cache_key = f'song_view_{song.id}_{device_id}'
    from django.core.cache import cache
    
    if not cache.get(cache_key):
        song.views += 1
        song.save(update_fields=['views'])
        cache.set(cache_key, True, 300)  # 5 minutes cooldown
    
    mp3s = song.mp3_files.all()  # Get all MP3s related to this song
    notes = song.notes.all()  # Get all notes related to this song
    lyric_lines = list(song.lyric_lines.all())  # Get all lyric lines related to this song
    references = song.references.all()  # Get all references related to this song
    comments = song.comments.filter(parent=None)  # Get top-level comments

    annotated_lines = []
    current_section = None

    for line in lyric_lines:
        # Determine if this line starts a new section.
        is_new_section = line.section != current_section
        if is_new_section:
            current_section = line.section
        annotated_lines.append({
            'line': line,
            'is_new_section': is_new_section,
        })

    mp3_timestamps = {}
    for line in song.lyric_lines.all():
        timestamps = {
            ts.mp3_file_id: ts.timestamp 
            for ts in line.timestamps.all()
        }
        mp3_timestamps[line.id] = json.dumps(timestamps)

    line_comment_counts = {
        item['lyric_line_id']: item['total']
        for item in LyricLineComment.objects.filter(lyric_line__song=song)
        .values('lyric_line_id')
        .annotate(total=Count('id'))
    }
    
    primary_composer = composer_links[0].composer if composer_links else song.composer_fk
    response = render(request, 'songs/song_detail.html', {
        'song': song,
        'composer_links': composer_links,
        'mp3s': mp3s,
        'notes': notes,
        'references': references,
        'mp3_timestamps': mp3_timestamps,
        'line_comment_counts': line_comment_counts,
        'annotated_lines': annotated_lines,
        'comments': comments,
        'related_songs': Song.objects.filter(
            composer_links__composer=primary_composer
        ).exclude(id=song.id).distinct()[:4] if primary_composer else Song.objects.exclude(id=song.id).order_by('-created_at')[:4],
        'related_blog_posts': BlogPost.objects.filter(published=True)[:3],
        'is_trainer': is_trainer(request.user),
        'youtube_timed_count': YouTubeTimestamp.objects.filter(song=song).count(),
    })
    
    # Set device_id cookie if new
    if not request.COOKIES.get('device_id'):
        response.set_cookie('device_id', device_id, max_age=365*24*60*60)  # 1 year
    
    return response


@require_http_methods(["GET", "POST"])
def lyric_line_comments(request, line_id):
    lyric_line = get_object_or_404(LyricLine, id=line_id)

    if request.method == 'GET':
        comments = lyric_line.comments.select_related('user').all()
        return JsonResponse({
            'success': True,
            'line_id': lyric_line.id,
            'comments': [
                {
                    'id': comment.id,
                    'text': comment.text,
                    'user': comment.user.username,
                    'created_at': comment.created_at.strftime('%B %d, %Y at %I:%M %p'),
                }
                for comment in comments
            ],
            'count': comments.count(),
            'can_comment': request.user.is_authenticated,
        })

    if not request.user.is_authenticated:
        return JsonResponse({'success': False, 'error': 'Authentication required'}, status=401)

    try:
        data = json.loads(request.body or '{}')
    except json.JSONDecodeError:
        data = {}

    text = (data.get('text') or request.POST.get('text') or '').strip()
    if not text:
        return JsonResponse({'success': False, 'error': 'Comment text is required'}, status=400)

    comment = LyricLineComment.objects.create(
        lyric_line=lyric_line,
        song=lyric_line.song,
        user=request.user,
        text=text,
    )

    return JsonResponse({
        'success': True,
        'comment': {
            'id': comment.id,
            'text': comment.text,
            'user': comment.user.username,
            'created_at': comment.created_at.strftime('%B %d, %Y at %I:%M %p'),
        },
        'count': lyric_line.comments.count(),
    })

def add_song(request):
    if request.method == "POST":
        song_form = SongForm(request.POST)
        composer_ids = [composer_id for composer_id in request.POST.getlist('composer_ids[]') if composer_id]
        if song_form.is_valid() and composer_ids:
            song = song_form.save(commit=False)
            song.lyrics = ""
            song.save()
            _save_composer_contributions(request, song, replacing=True)
            _save_lyric_sections(request, song)
            return redirect("song_list")
        else:
            if not composer_ids:
                song_form.add_error(None, "Please add at least one composer.")
    else:
        song_form = SongForm()

    return render(request, "songs/add_song.html", {
        "song_form": song_form,
        "composer_choices": Composer.objects.order_by('name'),
        "composition_type_choices": SongComposerContribution.COMPOSITION_TYPE_CHOICES,
    })


def _save_composer_contributions(request, song, replacing=False):
    if replacing:
        song.composer_links.all().delete()

    composer_ids = request.POST.getlist('composer_ids[]')
    composition_types = request.POST.getlist('composition_types[]')

    links = []
    for index, composer_id in enumerate(composer_ids):
        if not composer_id:
            continue
        composition_type = composition_types[index] if index < len(composition_types) else 'original'
        try:
            composer = Composer.objects.get(id=int(composer_id))
        except (ValueError, Composer.DoesNotExist):
            continue
        links.append((composer, composition_type))

    for index, (composer, composition_type) in enumerate(links, start=1):
        SongComposerContribution.objects.create(
            song=song,
            composer=composer,
            composition_type=composition_type,
            position=index,
        )

    if links:
        primary_composer, primary_type = links[0]
        song.composer_fk = primary_composer
        song.composer = primary_composer.name
        song.composition_type = primary_type
        song.save(update_fields=['composer_fk', 'composer', 'composition_type'])


def _save_lyric_sections(request, song, replacing=False):
    """
    Parse section POST data and upsert LyricLine/Section objects.

    When replacing=True (edit flow) we diff against existing data so that
    LyricLine rows whose text+order haven't changed keep their primary key —
    and therefore keep all their LyricTimestamp (sync) and LyricLineComment rows.
    Only genuinely new lines are inserted; genuinely removed lines are deleted
    (which cascades their timestamps away naturally).

    When replacing=False (add flow) we just create everything from scratch.
    """
    # ------------------------------------------------------------------ #
    # 1. Parse the incoming form data into a clean in-memory structure     #
    # ------------------------------------------------------------------ #
    incoming_sections = []   # list of {title, instruction, lines: [{text, instruction, global_order}]}
    global_order = 1
    index = 1

    while f"lyrics_title_{index}" in request.POST:
        section_title = request.POST.get(f"lyrics_title_{index}", "").strip()
        lyrics_text   = request.POST.get(f"lyrics_{index}", "").strip()

        sec_matches   = re.findall(r"\((.*?)\)", section_title)
        sec_instr     = " ".join(sec_matches) if sec_matches else None
        clean_sec     = re.sub(r"\s*\(.*?\)", "", section_title).strip()

        lines = []
        for raw_line in lyrics_text.splitlines():
            line_matches  = re.findall(r"\((.*?)\)", raw_line)
            line_instr    = " ".join(line_matches) if line_matches else None
            clean_line    = re.sub(r"\s*\(.*?\)", "", raw_line).strip()
            if clean_line:
                lines.append({
                    'text': clean_line,
                    'instruction': line_instr,
                    'order': global_order,
                })
                global_order += 1

        incoming_sections.append({
            'title': clean_sec,
            'instruction': sec_instr,
            'position': index,
            'lines': lines,
        })
        index += 1

    # ------------------------------------------------------------------ #
    # 2. Fast path for add_song (no existing data to diff)                #
    # ------------------------------------------------------------------ #
    if not replacing:
        all_lyric_lines = []
        for sec_data in incoming_sections:
            section = Section.objects.create(
                song=song,
                name=sec_data['title'],
                instruction=sec_data['instruction'],
                position=sec_data['position'],
            )
            for line_data in sec_data['lines']:
                LyricLine.objects.create(
                    song=song,
                    section=section,
                    text=line_data['text'],
                    instruction=line_data['instruction'],
                    order=line_data['order'],
                )
                all_lyric_lines.append(line_data['text'])
        song.lyrics = "\n".join(all_lyric_lines)
        song.save()
        return

    # ------------------------------------------------------------------ #
    # 3. Diff/upsert path for edit_song                                   #
    # ------------------------------------------------------------------ #

    # Load existing sections keyed by position for quick lookup
    existing_sections = {s.position: s for s in song.sections.all()}
    incoming_positions = {s['position'] for s in incoming_sections}

    # Delete sections (and their lines/timestamps via cascade) that no longer exist
    for pos, sec in list(existing_sections.items()):
        if pos not in incoming_positions:
            sec.delete()

    all_lyric_lines = []

    for sec_data in incoming_sections:
        pos = sec_data['position']

        # Upsert section
        if pos in existing_sections:
            section = existing_sections[pos]
            changed = False
            if section.name != sec_data['title']:
                section.name = sec_data['title']
                changed = True
            if section.instruction != sec_data['instruction']:
                section.instruction = sec_data['instruction']
                changed = True
            if changed:
                section.save(update_fields=['name', 'instruction'])
        else:
            section = Section.objects.create(
                song=song,
                name=sec_data['title'],
                instruction=sec_data['instruction'],
                position=pos,
            )

        # Build a lookup of existing lines in this section: (text, order) → LyricLine
        existing_lines = {
            (ll.text, ll.order): ll
            for ll in section.lyric_lines.all()
        }
        incoming_line_keys = {(ld['text'], ld['order']) for ld in sec_data['lines']}

        # Delete lines that are no longer present (cascades timestamps)
        for key, ll in list(existing_lines.items()):
            if key not in incoming_line_keys:
                ll.delete()

        for line_data in sec_data['lines']:
            key = (line_data['text'], line_data['order'])
            if key in existing_lines:
                # Line unchanged — keep the row (and its timestamps) as-is.
                # Only update instruction if it changed.
                ll = existing_lines[key]
                if ll.instruction != line_data['instruction']:
                    ll.instruction = line_data['instruction']
                    ll.save(update_fields=['instruction'])
            else:
                # New or moved line — create fresh (no timestamps to lose)
                LyricLine.objects.create(
                    song=song,
                    section=section,
                    text=line_data['text'],
                    instruction=line_data['instruction'],
                    order=line_data['order'],
                )

            all_lyric_lines.append(line_data['text'])

    song.lyrics = "\n".join(all_lyric_lines)
    song.save()


@login_required
def edit_song(request, song_id):
    song = get_object_or_404(Song, id=song_id)

    if request.method == "POST":
        song_form = SongForm(request.POST, instance=song)
        composer_ids = [composer_id for composer_id in request.POST.getlist('composer_ids[]') if composer_id]
        if song_form.is_valid() and composer_ids:
            song_form.save()
            _save_composer_contributions(request, song, replacing=True)
            _save_lyric_sections(request, song, replacing=True)
            return redirect("song_detail", slug=song.slug)
        if not composer_ids:
            song_form.add_error(None, "Please add at least one composer.")
    else:
        song_form = SongForm(instance=song)

    # Build existing sections for pre-filling the form
    sections_data = []
    current_section = None
    lines_buffer = []

    for line in song.lyric_lines.select_related("section").order_by("order"):
        if line.section != current_section:
            if current_section is not None:
                sections_data.append({
                    "title": current_section.name,
                    "lyrics": "\n".join(lines_buffer),
                })
            current_section = line.section
            lines_buffer = []
        text = line.text
        if line.instruction:
            text += f" ({line.instruction})"
        lines_buffer.append(text)

    if current_section is not None:
        sections_data.append({
            "title": current_section.name,
            "lyrics": "\n".join(lines_buffer),
        })

    return render(request, "songs/edit_song.html", {
        "song_form": song_form,
        "song": song,
        "sections_data": sections_data,
        "composer_choices": Composer.objects.order_by('name'),
        "composition_type_choices": SongComposerContribution.COMPOSITION_TYPE_CHOICES,
        "composer_links_data": list(song.composer_links.values('composer_id', 'composition_type').order_by('position')),
    })

# 🎵 Delete a Song
@trainer_required
@require_http_methods(["DELETE"])
def delete_song(request, song_id):
    try:
        song = Song.objects.get(id=song_id)
        # Delete all LyricTimestamps related to the song
        LyricTimestamp.objects.filter(lyric_line__song=song).delete()
        # Delete all MP3 files related to the song
        song.mp3_files.all().delete()
        song.delete()
        return JsonResponse({'status': 'success', 'success': True})
    except Song.DoesNotExist:
        return JsonResponse({'status': 'error', 'message': 'Song not found', 'success': False}, status=404)

# Edit functions via JS

@trainer_required
def save_lyrics(request, song_id):
    data = json.loads(request.body)
    song = get_object_or_404(Song, id=song_id)
    song.lyrics = data['lyrics']
    song.save()
    return JsonResponse({'success': True})

# 🎵 Edit MP3 File (Update Voice Part)
@trainer_required
def save_mp3(request):
    if request.method == 'POST':
        data = json.loads(request.body)
        mp3 = get_object_or_404(MP3File, id=data['mp3_id'])
        mp3.voice_part = data['voice_part']
        mp3.save()
        return JsonResponse({'success': True})
    return JsonResponse({'success': False}, status=400)

# 🎵 Add New MP3 File (🔗 Requires song_id)
@trainer_required
def add_mp3(request, song_id):
    song = get_object_or_404(Song, id=song_id)
    file = request.FILES.get('file')
    voice_part = request.POST.get('voice_part')
    
    if file and voice_part:
        mp3 = MP3File.objects.create(song=song, file=file, voice_part=voice_part)
        return JsonResponse({'success': True, 'mp3_id': mp3.id})
    
    return JsonResponse({'success': False}, status=400)

@trainer_required
@require_http_methods(["DELETE"])
def delete_mp3(request, mp3_id):
    try:
        mp3_file = MP3File.objects.get(id=mp3_id)
        LyricTimestamp.objects.filter(mp3_file=mp3_file).delete()
        mp3_file.delete()
        return JsonResponse({'status': 'success',  'success': True})
    except MP3File.DoesNotExist:
        return JsonResponse({'status': 'error', 'message': 'MP3 file not found', 'success': False}, status=404)

# 📝 Add a Note (🔗 Requires song_id)
@trainer_required
def add_note(request, song_id):
    if request.method == 'POST':
        song = get_object_or_404(Song, id=song_id)
        data = json.loads(request.body)
        Note.objects.create(song=song, section=data['section'], content=data['content'])
        return JsonResponse({'success': True})
    
    return JsonResponse({'success': False}, status=400)

# 🔗 Add a Reference (🔗 Requires song_id)
@trainer_required
def add_reference(request, song_id):
    if request.method == 'POST':
        song = get_object_or_404(Song, id=song_id)
        data = json.loads(request.body)
        Reference.objects.create(song=song, link=data['link'])
        return JsonResponse({'success': True})
    
    return JsonResponse({'success': False}, status=400)

# ---------------- Lyric Syncing Code --------------------

def sync_lyrics(request, mp3_id):
    """Render the lyric syncing page for a specific MP3 file"""
    mp3_file = get_object_or_404(MP3File, id=mp3_id)
    lyrics = mp3_file.song.lyric_lines.all()
    
    # Get existing timestamps for this MP3
    timestamps = {
        ts.lyric_line_id: ts.timestamp 
        for ts in mp3_file.lyric_timestamps.all()
    }
    
    return render(request, "songs/sync_lyrics.html", {
        "mp3_file": mp3_file,
        "song": mp3_file.song,
        "lyrics": lyrics,
        "timestamps": timestamps,
    })

@trainer_required
@require_http_methods(["POST"])
def save_timestamp(request):
    data = json.loads(request.body)
    lyric_id = data.get('lyric_id')
    mp3_id = data.get('mp3_id')
    timestamp = data.get('timestamp')

    try:
        lyric_line = LyricLine.objects.get(id=lyric_id)
        mp3_file = MP3File.objects.get(id=mp3_id)
        
        timestamp_obj, created = LyricTimestamp.objects.update_or_create(
            lyric_line=lyric_line,
            mp3_file=mp3_file,
            defaults={'timestamp': timestamp}
        )
        
        return JsonResponse({'success': True})
    except (LyricLine.DoesNotExist, MP3File.DoesNotExist):
        return JsonResponse({'success': False}, status=404)
    

@trainer_required
@require_http_methods(["DELETE"])
def delete_timestamp(request):
    data = json.loads(request.body)
    lyric_id = data.get('lyric_id')
    mp3_id = data.get('mp3_id')
    try:
        lyric_line = LyricLine.objects.get(id=lyric_id)
        mp3_file = MP3File.objects.get(id=mp3_id)
        
        timestamp_obj = LyricTimestamp.objects.filter(
            lyric_line=lyric_line,
            mp3_file=mp3_file
        ).first()
        
        if timestamp_obj:
            timestamp_obj.delete()
            return JsonResponse({'success': True})
        else:
            return JsonResponse({'success': False, 'message': 'Timestamp not found'}, status=404)
    except (LyricLine.DoesNotExist, MP3File.DoesNotExist):
        return JsonResponse({'success': False, 'message': 'Lyric or MP3 not found'}, status=404)

def generate_lrc(request, song_id):
    """Generate and download an LRC file"""
    song = get_object_or_404(MP3File, id=song_id)
    lyrics = LyricLine.objects.filter(mp3=song).order_by("timestamp")

    lrc_content = ""
    for lyric in lyrics:
        if lyric.timestamp is not None:
            minutes = int(lyric.timestamp // 60)
            seconds = lyric.timestamp % 60
            lrc_content += f"[{minutes:02}:{seconds:05.2f}] {lyric.text}\n"

    response = HttpResponse(lrc_content, content_type="text/plain")
    response["Content-Disposition"] = f'attachment; filename="{song.voice_part}.lrc"'
    return response

@trainer_required
@require_http_methods(["DELETE"])
def delete_lyric(request, lyric_id):
    try:
        lyric = LyricLine.objects.get(id=lyric_id)
        lyric.delete()
        return JsonResponse({'status': 'success'})
    except LyricLine.DoesNotExist:
        return JsonResponse({'status': 'error', 'message': 'Lyric line not found'}, status=404)


# ---------------- Immersive mode / YouTube lyric syncing --------------------


def _format_seconds(value):
    """Format seconds as m:ss for labels in the player screens."""
    if value is None:
        return ''
    total = max(0, int(round(value)))
    return f'{total // 60}:{total % 60:02d}'


def _youtube_lyric_lines(song):
    """Build the ordered lyric rows used by the immersive and sync screens."""
    timings = dict(
        YouTubeTimestamp.objects.filter(song=song).values_list('lyric_line_id', 'timestamp')
    )

    rows = []
    previous_section_id = object()
    for line in song.lyric_lines.select_related('section').all():
        starts_section = line.section_id is not None and line.section_id != previous_section_id
        timestamp = timings.get(line.id)
        rows.append({
            'line': line,
            'time': timestamp,
            'timed': timestamp is not None,
            'time_label': _format_seconds(timestamp),
            'starts_section': starts_section,
        })
        previous_section_id = line.section_id

    return rows, timings


def _suggested_songs(song, limit=3):
    """Pick the next songs worth opening in immersive mode."""
    candidates = (
        Song.objects.exclude(id=song.id)
        .exclude(title__iexact=song.title)
        .exclude(youtube_link__isnull=True)
        .exclude(youtube_link='')
        .order_by('-created_at')
    )

    contribution = song.composer_links.select_related('composer').first()
    primary_composer = contribution.composer if contribution else song.composer_fk

    picked = []
    seen = {song.id}
    seen_titles = {song.title.strip().lower()}
    if primary_composer:
        related = candidates.filter(composer_links__composer=primary_composer).distinct()
        for candidate in related:
            title_key = candidate.title.strip().lower()
            if (candidate.id in seen or title_key in seen_titles or
                    not extract_youtube_id(candidate.youtube_link)):
                continue
            picked.append(candidate)
            seen.add(candidate.id)
            seen_titles.add(title_key)
            if len(picked) >= limit:
                return picked

    for candidate in candidates:
        title_key = candidate.title.strip().lower()
        if (candidate.id in seen or title_key in seen_titles or
                not extract_youtube_id(candidate.youtube_link)):
            continue
        picked.append(candidate)
        seen.add(candidate.id)
        seen_titles.add(title_key)
        if len(picked) >= limit:
            break
    return picked


def _song_is_liked(request, song):
    if request.user.is_authenticated:
        return SongLike.objects.filter(song=song, user=request.user).exists()
    device_id = request.COOKIES.get('device_id')
    if not device_id:
        return False
    return SongLike.objects.filter(song=song, device_id=device_id).exists()


def song_immersive(request, slug):
    """Cinematic practice screen: YouTube video plus lyrics that follow along."""
    song = get_object_or_404(Song, slug=slug)
    video_id = extract_youtube_id(song.youtube_link)
    if not video_id:
        messages.info(request, "Add a YouTube link to this song to use immersive mode.")
        return redirect('song_detail', slug=song.slug)

    rows, timings = _youtube_lyric_lines(song)
    device_id = request.COOKIES.get('device_id') or str(uuid.uuid4())
    response = render(request, 'songs/immersive.html', {
        'song': song,
        'video_id': video_id,
        'rows': rows,
        'synced_count': len(timings),
        'total_count': len(rows),
        'suggested_songs': _suggested_songs(song),
        'is_liked': _song_is_liked(request, song),
        'is_trainer': is_trainer(request.user),
    })
    if request.COOKIES.get('device_id') != device_id:
        response.set_cookie('device_id', device_id, max_age=365 * 24 * 60 * 60)
    return response


@require_http_methods(["POST"])
def like_song(request, slug):
    """Like a song once per signed-in user or anonymous device."""
    song = get_object_or_404(Song, slug=slug)

    device_id = None
    new_device_id = None
    if request.user.is_authenticated:
        like, created = SongLike.objects.get_or_create(
            song=song, user=request.user, defaults={'device_id': None}
        )
    else:
        device_id = request.COOKIES.get('device_id')
        if not device_id:
            device_id = str(uuid.uuid4())
            new_device_id = device_id
        like, created = SongLike.objects.get_or_create(
            song=song, device_id=device_id, defaults={'user': None}
        )

    if created:
        Song.objects.filter(pk=song.pk).update(likes=F('likes') + 1)
    song.refresh_from_db(fields=['likes'])

    response = JsonResponse({
        'success': True,
        'liked': True,
        'created': created,
        'likes': song.likes,
    })
    if new_device_id:
        response.set_cookie('device_id', new_device_id, max_age=365 * 24 * 60 * 60)
    return response


@trainer_required
def youtube_sync(request, slug):
    """Studio for timing each lyric line against the song's YouTube video."""
    song = get_object_or_404(Song, slug=slug)
    video_id = extract_youtube_id(song.youtube_link)
    if not video_id:
        messages.info(request, "Add a YouTube link to this song before syncing lyrics.")
        return redirect('song_detail', slug=song.slug)

    rows, timings = _youtube_lyric_lines(song)
    return render(request, 'songs/sync_youtube.html', {
        'song': song,
        'video_id': video_id,
        'rows': rows,
        'synced_count': len(timings),
        'total_count': len(rows),
    })


def _youtube_sync_forbidden():
    return JsonResponse(
        {'success': False, 'error': 'Only trainers can sync lyrics.'},
        status=403,
    )


@require_http_methods(["POST", "DELETE"])
def youtube_timestamps(request, slug):
    """Create, remove, shift or clear YouTube lyric timings for one song."""
    song = get_object_or_404(Song, slug=slug)
    if not is_trainer(request.user):
        return _youtube_sync_forbidden()
    if not extract_youtube_id(song.youtube_link):
        return JsonResponse(
            {'success': False, 'error': 'This song has no YouTube link yet.'},
            status=400,
        )

    try:
        data = json.loads(request.body or '{}')
    except (TypeError, ValueError):
        return JsonResponse({'success': False, 'error': 'Invalid JSON body.'}, status=400)
    if not isinstance(data, dict):
        return JsonResponse({'success': False, 'error': 'Invalid JSON body.'}, status=400)

    if request.method == 'DELETE':
        line_id = data.get('line_id')
        deleted, _ = YouTubeTimestamp.objects.filter(
            song=song, lyric_line_id=line_id
        ).delete()
        if not deleted:
            return JsonResponse(
                {'success': False, 'error': 'No timing saved for that line.'},
                status=404,
            )
        return JsonResponse({'success': True, 'line_id': line_id})

    if data.get('clear'):
        deleted, _ = YouTubeTimestamp.objects.filter(song=song).delete()
        return JsonResponse({'success': True, 'cleared': True, 'deleted': deleted})

    if 'shift' in data:
        try:
            shift = float(data['shift'])
        except (TypeError, ValueError):
            return JsonResponse({'success': False, 'error': 'Invalid shift.'}, status=400)
        if not math.isfinite(shift) or abs(shift) > 30:
            return JsonResponse({'success': False, 'error': 'Invalid shift.'}, status=400)

        timings = []
        for timing in YouTubeTimestamp.objects.filter(song=song):
            timing.timestamp = max(0.0, timing.timestamp + shift)
            timing.save(update_fields=['timestamp', 'updated_at'])
            timings.append({
                'line_id': timing.lyric_line_id,
                'timestamp': round(timing.timestamp, 3),
            })
        return JsonResponse({'success': True, 'timestamps': timings})

    line_id = data.get('line_id')
    try:
        lyric_line = song.lyric_lines.get(id=line_id)
    except (LyricLine.DoesNotExist, TypeError, ValueError):
        return JsonResponse(
            {'success': False, 'error': 'That lyric line is not part of this song.'},
            status=404,
        )

    try:
        timestamp = float(data.get('timestamp'))
    except (TypeError, ValueError):
        return JsonResponse({'success': False, 'error': 'Invalid timestamp.'}, status=400)
    if not math.isfinite(timestamp) or timestamp < 0 or timestamp > 86400:
        return JsonResponse({'success': False, 'error': 'Invalid timestamp.'}, status=400)

    timing, created = YouTubeTimestamp.objects.update_or_create(
        song=song,
        lyric_line=lyric_line,
        defaults={'timestamp': round(timestamp, 3)},
    )
    return JsonResponse({
        'success': True,
        'line_id': lyric_line.id,
        'timestamp': timing.timestamp,
        'created': created,
    })

@login_required
def add_song_comment(request, song_id):
    song = get_object_or_404(Song, pk=song_id)
    
    if request.method == 'POST':
        text = request.POST.get('comment_text')
        
        if not text:
            return JsonResponse({'error': 'Comment text is required'}, status=400)
        
        # Create the new comment for the song
        comment = Comment.objects.create(
            song=song,
            user=request.user,
            text=text
        )
        
        return JsonResponse({
            'id': comment.id,
            'text': comment.text,
            'likes': comment.likes,
            'dislikes': comment.dislikes
        })
    
    # Return a page with the comment form (or a simple JSON response if needed)
    return render(request, 'add_comment.html', {'song': song})


# Like a comment
def like_comment(request, comment_id):
    comment = get_object_or_404(Comment, id=comment_id)
    comment.likes += 1
    comment.save()
    
    # You can return a JSON response or redirect as necessary
    return JsonResponse({'likes': comment.likes})

# Dislike a comment
@login_required
def dislike_comment(request, comment_id):
    comment = get_object_or_404(Comment, id=comment_id)
    comment.dislikes += 1
    comment.save()
    
    return JsonResponse({'dislikes': comment.dislikes})

# Reply to a comment
@login_required
def reply_comment(request, comment_id):
    parent_comment = get_object_or_404(Comment, id=comment_id)
    
    if request.method == "POST":
        text = request.POST.get('text')
        if text:
            reply = Comment.objects.create(
                text=text,
                parent=parent_comment,
                song=parent_comment.song,
                user=request.user  # Assuming you have a user model
            )
            return redirect('song_detail', song_id=parent_comment.song.id)
    
    return render(request, 'comments/reply_comment.html', {'parent_comment': parent_comment})

@login_required
def upload_voicenote(request, song_slug):

    song = Song.objects.get(slug=song_slug)

    latest_request = VoiceNoteRequest.objects.order_by('-created_at').first()

    # Check if there's no active request
    if not latest_request:
        messages.warning(request, "No upcoming ministries found.")
        return redirect('home')

    # Retrieve voice notes uploaded by the current user for the latest request
    user_voice_notes = VoiceNote.objects.filter(
        voicenote_request=latest_request
    )

    voicenotes_present = len(user_voice_notes) > 1

    # Filter the voice notes by voice part
    voice_notes_by_part = {
        'Soprano': user_voice_notes.filter(voice_part='Soprano'),
        'Alto': user_voice_notes.filter(voice_part='Alto'),
        'Tenor': user_voice_notes.filter(voice_part='Tenor'),
        'Bass': user_voice_notes.filter(voice_part='Bass'),
        'Other': user_voice_notes.filter(voice_part='Other'),
    }

    is_trainer = request.user.groups.filter(name="Trainers").exists() if request.user.is_authenticated else False

    if request.method == 'POST':
        form = VoiceNoteForm(request.POST, request.FILES)
        if form.is_valid():
            # Ensure that only one voice note per voice part can be uploaded
            existing_voicenote = song.voice_notes.filter(uploader=request.user).first()
            
            if existing_voicenote:
                messages.info(request, "You've already uploaded a voicenote for this song.")
                # If there's already a voice note for that voice part, redirect with an error
                return render(request, "songs/upload_voicenote.html", {'form': form, 'song': song, 'is_trainer': is_trainer, 'voice_notes_by_part': voice_notes_by_part})

            voice_note = form.save(commit=False)
            voice_note.song = song
            voice_note.uploader = request.user
            voice_note.save()
            return render(request, "songs/upload_voicenote.html", {'form': form, 'song': song, 'is_trainer': is_trainer, 'voice_notes_by_part': voice_notes_by_part})
    else:
        form = VoiceNoteForm()

    shareable_url = request.build_absolute_uri(reverse('upload_voicenotes_for_request'))  # Generate the absolute URL

    return render(request, "songs/upload_voicenote.html", {'form': form, 'song': song, 'is_trainer': is_trainer, 'voice_notes_by_part': voice_notes_by_part, 'latest_request': latest_request, 'voicenotes_present': voicenotes_present, 'shareable_url': shareable_url})


@login_required
def delete_voicenote(request, song_slug, voicenote_id):
    song = Song.objects.get(slug=song_slug)
    voice_note = get_object_or_404(VoiceNote, id=voicenote_id)
    
    if voice_note.uploader == request.user or request.user.groups.filter(name="Trainers").exists():
        voice_note.delete()
        messages.success(request, "Deleted voicenote.")
        return redirect(upload_voicenotes_for_request)
    else:
        # Show an error or permission denied
        return redirect(upload_voicenotes_for_request)


# Ensure only Trainers can access
@user_passes_test(lambda u: u.groups.filter(name='Trainers').exists())
def approve_voicenote(request, song_slug, voicenote_id):
    print(f"Voice note ID: {voicenote_id}")
    song = get_object_or_404(Song, slug=song_slug)  # Get the Song based on slug
    voice_note = get_object_or_404(VoiceNote, id=voicenote_id)

    if not voice_note:
        messages.warning(request, "Voicenote not found")
        return redirect('upload_voicenote', song_slug=song_slug)
    
    # If you found the voice note, approve it
    voice_note.approved = True
    voice_note.save()

    messages.success(request, f"{voice_note.uploader.username}'s Voice note for '{song.title}' approved successfully!")

    # Redirect back to the song detail page
    return redirect('upload_voicenote', song_slug=song_slug)

@login_required
def add_comment(request, song_slug):
    """Add a comment to a song"""
    if request.method == 'POST':
        song = get_object_or_404(Song, slug=song_slug)
        text = request.POST.get('comment_text', '').strip()
        parent_id = request.POST.get('parent_id')
        
        if text:
            comment = Comment.objects.create(
                song=song,
                user=request.user,
                text=text,
                parent_id=parent_id if parent_id else None
            )
            return JsonResponse({
                'success': True,
                'comment': {
                    'id': comment.id,
                    'text': comment.text,
                    'user': comment.user.username,
                    'created_at': comment.created_at.strftime('%B %d, %Y at %I:%M %p'),
                    'parent_id': comment.parent_id
                }
            })
        return JsonResponse({'success': False, 'error': 'Comment text is required'})
    return JsonResponse({'success': False, 'error': 'Invalid request method'})

@login_required
def delete_comment(request, comment_id):
    """Delete a comment (only by owner or admin)"""
    if request.method == 'DELETE':
        comment = get_object_or_404(Comment, id=comment_id)
        
        # Check if user is owner or admin
        if comment.user == request.user or request.user.is_staff:
            comment.delete()
            return JsonResponse({'success': True})
        return JsonResponse({'success': False, 'error': 'Permission denied'})
    return JsonResponse({'success': False, 'error': 'Invalid request method'})

@login_required
def like_comment(request, comment_id):
    """Toggle like on a comment"""
    if request.method == 'POST':
        comment = get_object_or_404(Comment, id=comment_id)
        
        # Check if user already liked this comment
        like_exists = CommentLike.objects.filter(comment=comment, user=request.user).first()
        
        if like_exists:
            # Unlike
            like_exists.delete()
            comment.likes -= 1
            comment.save()
            return JsonResponse({'success': True, 'liked': False, 'likes': comment.likes})
        else:
            # Like
            CommentLike.objects.create(comment=comment, user=request.user)
            comment.likes += 1
            comment.save()
            return JsonResponse({'success': True, 'liked': True, 'likes': comment.likes})
    
    return JsonResponse({'success': False, 'error': 'Invalid request method'})

@login_required
def add_voicenote_request(request):
    if request.method == 'POST':
        form = VoiceNoteRequestForm(request.POST)
        if form.is_valid():
            form.save()
            return redirect('home')  # create this later
    else:
        form = VoiceNoteRequestForm()
    return render(request, 'voicenotes/add_voicenote_request.html', {'form': form})

@login_required
def upload_voicenotes_for_request(request):
    latest_request = VoiceNoteRequest.objects.order_by('-created_at').first()

    if not latest_request:
        messages.warning(request, "No upcoming ministries found.")
        return redirect('home')

    if request.method == 'POST':
        form = VoiceNoteForm(request.POST, request.FILES)
        song_id = request.POST.get('song_id')
        song = Song.objects.get(id=song_id)

        if form.is_valid():
            voicenote = form.save(commit=False)
            voicenote.song = song
            voicenote.uploader = request.user
            voicenote.voicenote_request = latest_request
            voicenote.save()
            messages.success(request, f"Voice Note for '{song.title}' uploaded.")
            return redirect('upload_voicenotes_for_request')

    else:
        form = VoiceNoteForm()

    # Get the user's voicenotes for the latest request
    user_voicenotes = VoiceNote.objects.filter(
        voicenote_request=latest_request,
        uploader=request.user
    )

    songs = latest_request.songs.all()
    return render(request, 'voicenotes/upload_vn_for_request.html', {
        'form': form,
        'songs': songs,
        'latest_request': latest_request,
        'user_voicenotes': user_voicenotes
    })


def request_song(request):
    """Receive a public request for song lyrics and/or a voice note."""
    if request.method != 'POST':
        return JsonResponse({'success': False, 'error': 'Invalid request method'}, status=405)

    wants_json = (
        request.headers.get('x-requested-with') == 'XMLHttpRequest'
        or 'application/json' in request.headers.get('accept', '')
    )

    def json_error(message, status=400, errors=None):
        payload = {'success': False, 'error': message}
        if errors:
            payload['errors'] = errors
        return JsonResponse(payload, status=status)

    form = SongRequestForm(request.POST)

    if not form.is_valid():
        errors = {
            field: [error['message'] for error in field_errors]
            for field, field_errors in form.errors.get_json_data().items()
        }
        message = 'Please check the highlighted fields and try again.'
        if wants_json:
            return json_error(message, errors=errors)
        for field_errors in errors.values():
            for error in field_errors:
                messages.error(request, error)
        return redirect(f"{reverse('song_list')}#request-song")

    # Honeypot tripped: pretend everything went fine so bots don't retry.
    if form.cleaned_data.get('website'):
        if wants_json:
            return JsonResponse({'success': True, 'message': 'Thanks! Your request was received.'})
        messages.success(request, 'Thanks! Your request was received.')
        return redirect(f"{reverse('song_list')}#request-song")

    # Light session-based throttle to curb repeat submissions.
    last_submitted = request.session.get('song_request_last')
    now = timezone.now().timestamp()
    if last_submitted and now - last_submitted < 30:
        message = 'You just sent a request. Please wait a moment before sending another.'
        if wants_json:
            return json_error(message, status=429)
        messages.warning(request, message)
        return redirect(f"{reverse('song_list')}#request-song")

    song_request = form.save()
    request.session['song_request_last'] = now

    sent, error = send_song_request(song_request)
    if sent:
        song_request.discord_sent = True
        song_request.discord_error = ''
    else:
        song_request.discord_error = error
    song_request.save(update_fields=['discord_sent', 'discord_error'])

    message = 'Thanks! Your song request was sent to the team.'
    if not sent:
        # The request is stored, so the team will still see it.
        logger.warning('Stored song request %s but Discord delivery failed: %s', song_request.pk, error)

    if wants_json:
        return JsonResponse({'success': True, 'message': message})
    messages.success(request, message)
    return redirect(f"{reverse('song_list')}#request-song")


def composer_list(request):
    composers = Composer.objects.annotate(contribution_count=Count('song_links__song', distinct=True))
    return render(request, 'songs/composer_list.html', {'composers': composers})


def composer_detail(request, slug):
    composer = get_object_or_404(Composer, slug=slug)
    songs = Song.objects.filter(composer_links__composer=composer).distinct().order_by('title')
    composition_types_by_song = {
        link.song_id: link.get_composition_type_display()
        for link in SongComposerContribution.objects.filter(song__in=songs, composer=composer)
    }
    other_composers = Composer.objects.exclude(id=composer.id)[:5]
    return render(request, 'songs/composer_detail.html', {
        'composer': composer,
        'songs': songs,
        'composition_types_by_song': composition_types_by_song,
        'other_composers': other_composers,
    })


def _detect_file_type(filename):
    ext = os.path.splitext(filename)[1].lower()
    if ext in ('.xml', '.musicxml', '.mxl'):
        return 'musicxml'
    elif ext in ('.pdf',):
        return 'pdf'
    elif ext in ('.mid', '.midi'):
        return 'midi'
    elif ext in ('.png', '.jpg', '.jpeg', '.gif', '.webp', '.bmp'):
        return 'image'
    return 'unknown'


def _process_musicxml(file_path, scoresheet):
    from .musicxml import extract_voicenotes_from_musicxml, ExtractedNote
    data = extract_voicenotes_from_musicxml(file_path)
    extracted = {}
    for part_name, notes in data.items():
        extracted[part_name] = [
            {
                'measure': n.measure,
                'beat': n.beat,
                'duration': n.duration_quarter,
                'step': n.step,
                'alter': n.alter,
                'octave': n.octave,
                'midi': n.midi,
                'is_rest': n.is_rest,
                'lyric': n.lyric,
            }
            for n in notes
        ]
    scoresheet.extracted_data = {'parts': extracted}
    scoresheet.processed = True
    scoresheet.save()


def _process_image(file_path, scoresheet):
    import base64
    import anthropic
    from django.conf import settings

    api_key = getattr(settings, 'ANTHROPIC_API_KEY', os.environ.get('ANTHROPIC_API_KEY', ''))
    if not api_key:
        scoresheet.error_message = "No Anthropic API key configured. Set ANTHROPIC_API_KEY in environment."
        scoresheet.save()
        return

    with open(file_path, 'rb') as f:
        image_data = base64.b64encode(f.read()).decode('utf-8')

    ext = os.path.splitext(file_path)[1].lower()
    media_type = {
        '.png': 'image/png',
        '.jpg': 'image/jpeg',
        '.jpeg': 'image/jpeg',
        '.gif': 'image/gif',
        '.webp': 'image/webp',
        '.bmp': 'image/bmp',
    }.get(ext, 'image/png')

    client = anthropic.Anthropic(api_key=api_key)

    prompt = """Analyze this sheet music image and extract the different voice parts (SATB).

For each voice part found, list the notes with:
- measure number
- beat position (1-4)
- note name (C, D, E, F, G, A, B)
- octave (3-5)
- whether it's a rest
- any lyrics attached

Return the result as a JSON object with this structure:
{
  "parts": {
    "Soprano": [{"measure": 1, "beat": 1.0, "duration": 1.0, "step": "C", "alter": 0, "octave": 4, "is_rest": false, "lyric": "A"}],
    "Alto": [...],
    "Tenor": [...],
    "Bass": [...]
  }
}

Only include parts that are actually present. Return ONLY the JSON, no other text."""

    try:
        response = client.messages.create(
            model="claude-sonnet-4-20250514",
            max_tokens=4096,
            messages=[{
                "role": "user",
                "content": [
                    {"type": "image", "source": {"type": "base64", "media_type": media_type, "data": image_data}},
                    {"type": "text", "text": prompt},
                ]
            }]
        )
        result_text = response.content[0].text.strip()
        if result_text.startswith('```'):
            result_text = result_text.split('```')[1]
            if result_text.startswith('json'):
                result_text = result_text[4:]
        extracted = json.loads(result_text)
        scoresheet.extracted_data = extracted
        scoresheet.processed = True
    except Exception as e:
        scoresheet.error_message = str(e)
    scoresheet.save()


@login_required
def upload_scoresheet(request, song_slug):
    song = get_object_or_404(Song, slug=song_slug)

    if request.method == 'POST':
        form = ScoreSheetForm(request.POST, request.FILES)
        if form.is_valid():
            uploaded_file = request.FILES['file']
            file_type = _detect_file_type(uploaded_file.name)

            if file_type == 'unknown':
                messages.error(request, "Unsupported file type. Please upload MusicXML (.xml, .musicxml, .mxl), PDF, or image (.png, .jpg).")
                return redirect('upload_scoresheet', song_slug=song.slug)

            scoresheet = ScoreSheet.objects.create(
                song=song,
                file=uploaded_file,
                file_type=file_type,
                uploaded_by=request.user,
            )

            file_path = scoresheet.file.path
            if file_type == 'musicxml':
                _process_musicxml(file_path, scoresheet)
            elif file_type in ('image', 'pdf'):
                _process_image(file_path, scoresheet)
            else:
                scoresheet.error_message = f"Processing not yet supported for {file_type} files."
                scoresheet.save()

            if scoresheet.processed:
                messages.success(request, f"Scoresheet processed successfully! Found {len(scoresheet.extracted_data.get('parts', {}))} voice parts.")
            elif scoresheet.error_message:
                messages.warning(request, f"Processing warning: {scoresheet.error_message}")

            return redirect('scoresheet_detail', scoresheet_id=scoresheet.id)
    else:
        form = ScoreSheetForm()

    return render(request, 'songs/upload_scoresheet.html', {
        'song': song,
        'form': form,
    })


def scoresheet_detail(request, scoresheet_id):
    scoresheet = get_object_or_404(ScoreSheet, id=scoresheet_id)
    parts = {}
    if scoresheet.extracted_data and 'parts' in scoresheet.extracted_data:
        parts = scoresheet.extracted_data['parts']

    return render(request, 'songs/scoresheet_detail.html', {
        'scoresheet': scoresheet,
        'parts': parts,
        'song': scoresheet.song,
    })


@login_required
def delete_scoresheet(request, scoresheet_id):
    scoresheet = get_object_or_404(ScoreSheet, id=scoresheet_id)
    song_slug = scoresheet.song.slug
    if request.user.is_superuser or scoresheet.uploaded_by == request.user:
        scoresheet.file.delete(save=False)
        scoresheet.delete()
        messages.success(request, "Scoresheet deleted.")
    else:
        messages.error(request, "You don't have permission to delete this scoresheet.")
    return redirect('song_detail', slug=song_slug)

# ---------------------------------------------------------------------------
# Playlists
#
# A playlist is a rehearsal setlist that can be shared as a single link.
# Creating one does not require an account: anonymous creators are remembered
# in the session so they can add more songs and reorder later on that device.
# ---------------------------------------------------------------------------

PLAYLIST_SESSION_KEY = 'playlist_ids'
MAX_SESSION_PLAYLISTS = 50


def _session_playlist_ids(request):
    ids = request.session.get(PLAYLIST_SESSION_KEY, [])
    return ids if isinstance(ids, list) else []


def _remember_playlist(request, playlist):
    ids = _session_playlist_ids(request)
    if playlist.id not in ids:
        ids.append(playlist.id)
        request.session[PLAYLIST_SESSION_KEY] = ids[-MAX_SESSION_PLAYLISTS:]


def _forget_playlist(request, playlist_id):
    ids = [pid for pid in _session_playlist_ids(request) if pid != playlist_id]
    request.session[PLAYLIST_SESSION_KEY] = ids


def _can_edit_playlist(request, playlist):
    if request.user.is_authenticated and playlist.owner_id == request.user.id:
        return True
    return playlist.id in _session_playlist_ids(request)


def _claim_playlist(request, playlist):
    """Attach a guest-created playlist to the user now that they're signed in."""
    if (
        request.user.is_authenticated
        and playlist.owner_id is None
        and playlist.id in _session_playlist_ids(request)
    ):
        playlist.owner = request.user
        playlist.save(update_fields=['owner'])
    return playlist


def _editable_playlists(request):
    playlists = Playlist.objects.annotate(item_count=Count('items'))
    session_ids = _session_playlist_ids(request)
    if request.user.is_authenticated:
        return playlists.filter(Q(owner=request.user) | Q(id__in=session_ids)).distinct()
    return playlists.filter(id__in=session_ids)


def _wants_json(request):
    return (
        request.headers.get('x-requested-with') == 'XMLHttpRequest'
        or 'application/json' in request.headers.get('accept', '')
    )


def _playlist_payload(playlist, song_ids_in=None):
    return {
        'id': playlist.id,
        'name': playlist.name,
        'slug': playlist.slug,
        'url': playlist.get_absolute_url(),
        'song_count': getattr(playlist, 'item_count', None) or playlist.song_count,
        'contains_song': bool(song_ids_in and playlist.id in song_ids_in),
        'is_public': playlist.is_public,
    }


def playlist_list(request):
    mine = list(_editable_playlists(request))
    mine_ids = [playlist.id for playlist in mine]
    public = (
        Playlist.objects
        .select_related('owner')
        .annotate(item_count=Count('items'))
        .filter(is_public=True, item_count__gt=0)
        .exclude(id__in=mine_ids)
        .order_by('-updated_at')[:24]
    )
    return render(request, 'songs/playlist_list.html', {
        'my_playlists': mine,
        'public_playlists': public,
    })


@require_http_methods(["GET"])
def playlist_mine(request):
    """JSON list used by the add-to-playlist dialog."""
    song_id = request.GET.get('song_id')
    playlists = list(_editable_playlists(request))

    containing = set()
    if song_id:
        containing = set(
            PlaylistItem.objects
            .filter(playlist__in=playlists, song_id=song_id)
            .values_list('playlist_id', flat=True)
        )

    return JsonResponse({
        'playlists': [_playlist_payload(playlist, containing) for playlist in playlists]
    })


def playlist_detail(request, slug):
    playlist = get_object_or_404(Playlist, slug=slug)
    can_edit = _can_edit_playlist(request, playlist)

    if not playlist.is_public and not can_edit:
        raise Http404

    playlist = _claim_playlist(request, playlist)

    viewed = request.session.get('viewed_playlists', [])
    if playlist.id not in viewed:
        Playlist.objects.filter(pk=playlist.id).update(views=F('views') + 1)
        viewed.append(playlist.id)
        request.session['viewed_playlists'] = viewed[-100:]
        playlist.refresh_from_db(fields=['views'])

    items = (
        playlist.items
        .select_related('song')
        .prefetch_related('song__mp3_files', 'song__composer_links__composer')
    )
    return render(request, 'songs/playlist_detail.html', {
        'playlist': playlist,
        'items': items,
        'can_edit': can_edit,
    })


@require_http_methods(["POST"])
def playlist_create(request):
    name = (request.POST.get('name') or '').strip()
    description = (request.POST.get('description') or '').strip()

    if not name:
        if _wants_json(request):
            return JsonResponse({'success': False, 'error': 'Give the playlist a name.'}, status=400)
        messages.error(request, 'Give the playlist a name.')
        return redirect('playlist_list')

    playlist = Playlist.objects.create(
        name=name[:255],
        description=description,
        owner=request.user if request.user.is_authenticated else None,
    )
    _remember_playlist(request, playlist)

    song = None
    song_id = request.POST.get('song_id')
    if song_id:
        song = Song.objects.filter(pk=song_id).first()
        if song:
            PlaylistItem.objects.create(playlist=playlist, song=song, position=1)

    if _wants_json(request):
        payload = _playlist_payload(playlist)
        payload['success'] = True
        payload['song_count'] = playlist.song_count
        return JsonResponse(payload)

    messages.success(request, f'Playlist "{playlist.name}" created.')
    return redirect(playlist.get_absolute_url())


def _editable_playlist_or_403(request, playlist_id):
    playlist = get_object_or_404(Playlist, pk=playlist_id)
    if not _can_edit_playlist(request, playlist):
        return playlist, JsonResponse(
            {'success': False, 'error': 'You can only change playlists you created on this device.'},
            status=403,
        )
    return playlist, None


@require_http_methods(["POST"])
def playlist_add_song(request, playlist_id):
    playlist, error = _editable_playlist_or_403(request, playlist_id)
    if error:
        return error

    song = get_object_or_404(Song, pk=request.POST.get('song_id'))
    next_position = (playlist.items.aggregate(highest=Max('position'))['highest'] or 0) + 1
    item, created = PlaylistItem.objects.get_or_create(
        playlist=playlist, song=song, defaults={'position': next_position}
    )
    if created:
        playlist.save(update_fields=['updated_at'])

    return JsonResponse({
        'success': True,
        'created': created,
        'song_count': playlist.song_count,
    })


@require_http_methods(["POST"])
def playlist_remove_song(request, playlist_id):
    playlist, error = _editable_playlist_or_403(request, playlist_id)
    if error:
        return error

    deleted, _ = playlist.items.filter(song_id=request.POST.get('song_id')).delete()
    if deleted:
        playlist.save(update_fields=['updated_at'])

    return JsonResponse({
        'success': True,
        'deleted': bool(deleted),
        'song_count': playlist.song_count,
    })


@require_http_methods(["POST"])
def playlist_move_song(request, playlist_id):
    playlist, error = _editable_playlist_or_403(request, playlist_id)
    if error:
        return error

    direction = request.POST.get('direction')
    if direction not in ('up', 'down'):
        return JsonResponse({'success': False, 'error': 'Invalid direction.'}, status=400)

    with transaction.atomic():
        items = list(playlist.items.select_for_update().all())
        index = next((i for i, item in enumerate(items) if str(item.song_id) == str(request.POST.get('song_id'))), None)
        if index is None:
            return JsonResponse({'success': False, 'error': 'Song is not in this playlist.'}, status=404)

        target = index - 1 if direction == 'up' else index + 1
        if 0 <= target < len(items):
            # Positions are normally distinct, but make them so before swapping.
            if len({item.position for item in items}) != len(items):
                for position, item in enumerate(items):
                    item.position = position
                    item.save(update_fields=['position'])
                items[index].refresh_from_db(fields=['position'])
                items[target].refresh_from_db(fields=['position'])

            first, second = items[index], items[target]
            first.position, second.position = second.position, first.position
            first.save(update_fields=['position'])
            second.save(update_fields=['position'])
            playlist.save(update_fields=['updated_at'])

    return JsonResponse({'success': True})


@require_http_methods(["POST"])
def playlist_visibility(request, playlist_id):
    playlist, error = _editable_playlist_or_403(request, playlist_id)
    if error:
        return error

    value = request.POST.get('is_public')
    playlist.is_public = (not playlist.is_public) if value is None else value in ('1', 'true', 'on')
    playlist.save(update_fields=['is_public', 'updated_at'])

    return JsonResponse({'success': True, 'is_public': playlist.is_public})


@require_http_methods(["POST"])
def playlist_delete(request, playlist_id):
    playlist, error = _editable_playlist_or_403(request, playlist_id)
    if error:
        return error

    playlist.delete()
    _forget_playlist(request, playlist_id)

    if _wants_json(request):
        return JsonResponse({'success': True})
    messages.success(request, 'Playlist deleted.')
    return redirect('playlist_list')
