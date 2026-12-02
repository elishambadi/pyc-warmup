import uuid

from django.db import models
from django.contrib.auth.models import User
from django.utils.text import slugify
from django.urls import reverse
from django.contrib.auth.models import Group


class Composer(models.Model):
    name = models.CharField(max_length=255)
    slug = models.SlugField(max_length=255, unique=True, blank=True)
    bio = models.TextField(blank=True, help_text="Short biography shown on the composer page")
    image = models.ImageField(upload_to='composers/', null=True, blank=True)
    image_url = models.URLField(blank=True, help_text="External image URL suggested by AI")
    born = models.CharField(max_length=100, blank=True, help_text="e.g. 1856 or March 3, 1856")
    died = models.CharField(max_length=100, blank=True)
    nationality = models.CharField(max_length=100, blank=True)
    website = models.URLField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['name']

    def __str__(self):
        return self.name

    def get_absolute_url(self):
        return reverse('composer_detail', args=[self.slug])

    def save(self, *args, **kwargs):
        if not self.slug:
            base = slugify(self.name)
            slug = base
            n = 1
            while Composer.objects.filter(slug=slug).exists():
                slug = f'{base}-{n}'
                n += 1
            self.slug = slug
        super().save(*args, **kwargs)


class SongComposerContribution(models.Model):
    COMPOSITION_TYPE_CHOICES = [
        ('original', 'Original'),
        ('arranged', 'Arranged'),
        ('transcribed', 'Transcribed'),
    ]

    song = models.ForeignKey('Song', on_delete=models.CASCADE, related_name='composer_links')
    composer = models.ForeignKey(Composer, on_delete=models.CASCADE, related_name='song_links')
    composition_type = models.CharField(max_length=20, choices=COMPOSITION_TYPE_CHOICES, default='original')
    position = models.PositiveIntegerField(default=1)

    class Meta:
        ordering = ['position', 'id']
        unique_together = ('song', 'composer')

    def __str__(self):
        return f"{self.song.title} - {self.composer.name} ({self.get_composition_type_display()})"


class Song(models.Model):
    COMPOSITION_TYPE_CHOICES = [
        ('original', 'Original'),
        ('arranged', 'Arranged'),
        ('transcribed', 'Transcribed'),
    ]

    title = models.CharField(max_length=255)
    lyrics = models.TextField()
    composer = models.CharField(max_length=255, null=True, blank=True)
    composer_fk = models.ForeignKey(
        Composer, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='songs', verbose_name='Composer (from table)'
    )
    composers = models.ManyToManyField(
        Composer,
        through='SongComposerContribution',
        related_name='composed_songs',
        blank=True
    )
    composition_type = models.CharField(
        max_length=20, choices=COMPOSITION_TYPE_CHOICES,
        default='original', blank=True
    )
    slug = models.SlugField(max_length=255, unique=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True)
    likes = models.IntegerField(default=0)  # new field for song likes
    youtube_link = models.URLField(null=True, blank=True)  # new field for YouTube link
    slogan = models.CharField(max_length=1024, null=True, blank=True)  # new field for slogan
    views = models.IntegerField(default=0)  # track page views

    def __str__(self):
        return self.title
    
    def get_absolute_url(self):
        return reverse("song_detail", args=[self.slug])

    @property
    def primary_composer_name(self):
        contribution = self.composer_links.select_related('composer').first()
        if contribution:
            return contribution.composer.name
        if self.composer_fk:
            return self.composer_fk.name
        return self.composer or ''

    @property
    def has_multiple_composers(self):
        return self.composer_links.count() > 1

    
    def save(self, *args, **kwargs):
        if not self.slug:
            composer_name = self.composer_fk.name if self.composer_fk else (self.composer or '')
            base_slug = slugify(f"{self.title} {composer_name}")
            unique_slug = base_slug
            counter = 1

            # Ensure uniqueness
            while Song.objects.filter(slug=unique_slug).exists():
                unique_slug = f"{base_slug}-{counter}"
                counter += 1

            self.slug = unique_slug

        super().save(*args, **kwargs)

class MP3File(models.Model):
    song = models.ForeignKey(Song, on_delete=models.CASCADE, related_name="mp3_files")
    file = models.FileField(upload_to='mp3/')
    voice_part = models.CharField(max_length=200, choices=[
        ('Soprano 1', 'Soprano 1'), ('Soprano 2', 'Soprano 2'),
        ('Alto 1', 'Alto 1'), ('Alto 2', 'Alto 2'),
        ('Tenor 1', 'Tenor 1'), ('Tenor 2', 'Tenor 2'),
        ('Bass 1', 'Bass 1'), ('Bass 2', 'Bass 2'),
        ('Lead 1', 'Lead 1'), ('Lead 2', 'Lead 2'),
        ('Other', 'Other')
    ])

    def __str__(self):
        return f"{self.song.title} - {self.voice_part}"

    def get_timestamps(self):
        """Get all timestamps for this MP3 file ordered by lyric line order"""
        return self.lyric_timestamps.select_related('lyric_line').order_by('lyric_line__order')

    @property
    def is_fully_synced(self):
        """Check if all lyric lines have timestamps for this MP3"""
        total_lyrics = self.song.lyric_lines.count()
        total_timestamps = self.lyric_timestamps.count()
        return total_lyrics == total_timestamps
    
class Section(models.Model):
    song = models.ForeignKey(Song, on_delete=models.CASCADE, related_name="sections")
    name = models.CharField(max_length=100, blank=True)
    position = models.IntegerField(null=True, blank=True, default=None)
    instruction = models.CharField(max_length=200, null=True, blank=True)
    passage = models.TextField(null=True, blank=True)  # new field for passage

    def __str__(self):
        return self.name

class LyricLine(models.Model):
    song = models.ForeignKey(Song, on_delete=models.CASCADE, related_name="lyric_lines")
    section = models.ForeignKey(Section, on_delete=models.CASCADE, related_name="lyric_lines", null=True, blank=True)
    text = models.TextField()
    VOICE_PART_CHOICES = [
        ('soprano', 'Soprano'),
        ('alto', 'Alto'),
        ('tenor', 'Tenor'),
        ('bass', 'Bass'),
    ]

    voice_part = models.CharField(
        max_length=10,
        choices=VOICE_PART_CHOICES,
        null=True,
        blank=True
    )

    order = models.IntegerField()
    instruction = models.CharField(max_length=200, null=True, blank=True)

    class Meta:
        ordering = ["order"]

    def __str__(self):
        return self.text[:60]


class LyricTimestamp(models.Model):
    lyric_line = models.ForeignKey(LyricLine, on_delete=models.CASCADE, related_name='timestamps')
    mp3_file = models.ForeignKey(MP3File, on_delete=models.CASCADE, related_name='lyric_timestamps')
    timestamp = models.FloatField(null=True, blank=True)

    class Meta:
        unique_together = ('lyric_line', 'mp3_file')


class YouTubeTimestamp(models.Model):
    """Lines the lyrics of a song up with its YouTube video.

    A song has a single YouTube video, so timestamps are keyed on the song
    rather than on a media file. `timestamp` is the number of seconds into the
    video at which the lyric line starts being sung.
    """

    song = models.ForeignKey(Song, on_delete=models.CASCADE, related_name='youtube_timestamps')
    lyric_line = models.ForeignKey(LyricLine, on_delete=models.CASCADE, related_name='youtube_timestamps')
    timestamp = models.FloatField()
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['timestamp', 'lyric_line__order']
        unique_together = ('song', 'lyric_line')

    def __str__(self):
        return f'{self.song.title} @ {self.timestamp:.2f}s - {self.lyric_line.text[:40]}'


class SongLike(models.Model):
    """One like per song, per signed-in user or per anonymous device."""

    song = models.ForeignKey(Song, on_delete=models.CASCADE, related_name='song_likes')
    user = models.ForeignKey(User, on_delete=models.CASCADE, null=True, blank=True, related_name='song_likes')
    device_id = models.CharField(max_length=64, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = (('song', 'user'), ('song', 'device_id'))

    def __str__(self):
        who = self.user.username if self.user else (self.device_id or 'anonymous')
        return f'{self.song.title} liked by {who}'


class LyricLineComment(models.Model):
    lyric_line = models.ForeignKey(LyricLine, on_delete=models.CASCADE, related_name='comments')
    song = models.ForeignKey(Song, on_delete=models.CASCADE, related_name='lyric_line_comments')
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='lyric_line_comments')
    text = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['created_at']

    def __str__(self):
        return f"{self.user.username} on line {self.lyric_line_id}: {self.text[:50]}"


# Song structure models

class SongStructure(models.Model):
    """Defines the order of sections in the song"""
    song = models.ForeignKey(Song, on_delete=models.CASCADE, related_name="structure")
    section = models.ForeignKey(Section, on_delete=models.CASCADE)
    order = models.PositiveIntegerField()

    class Meta:
        ordering = ["order"]

    def __str__(self):
        return f"{self.song.title} - {self.section.name} (Part {self.order})"


class Note(models.Model):
    song = models.ForeignKey(Song, on_delete=models.CASCADE, related_name="notes")
    section = models.CharField(max_length=100)
    content = models.TextField()

class Reference(models.Model):
    song = models.ForeignKey(Song, on_delete=models.CASCADE, related_name="references")
    link = models.URLField()


class Comment(models.Model):
    song = models.ForeignKey(Song, on_delete=models.CASCADE, related_name="comments", default=1)
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="comments", default=1)
    parent = models.ForeignKey('self', on_delete=models.CASCADE, related_name="replies", null=True, blank=True)
    
    text = models.TextField()
    likes = models.IntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.user.username} on {self.song.title}: {self.text[:50]}"


class CommentLike(models.Model):
    comment = models.ForeignKey(Comment, on_delete=models.CASCADE, related_name="comment_likes")
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="comment_likes")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ('comment', 'user')

    def __str__(self):
        return f"{self.user.username} liked comment {self.comment.id}"



class VoiceNoteRequest(models.Model):
    title = models.CharField(max_length=255)
    songs = models.ManyToManyField('Song')  # assuming you already have a Song model
    deadline = models.DateField()

    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.title} (Deadline: {self.deadline})"



class VoiceNote(models.Model):
    song = models.ForeignKey(Song, on_delete=models.CASCADE, related_name='voice_notes')  # Multiple voice notes per song
    file = models.FileField(upload_to='voice_notes/')
    uploader = models.ForeignKey(User, on_delete=models.CASCADE, related_name='uploaded_voice_notes')
    voice_part = models.CharField(max_length=200, choices=[  # Specify the voice part
        ('Soprano', 'Soprano'),
        ('Alto', 'Alto'),
        ('Tenor', 'Tenor'),
        ('Bass', 'Bass'),
        ('Other', 'Other'),
    ])
    approved = models.BooleanField(default=False)
    comment = models.TextField(blank=True, null=True)  # Comment field to specify voice type
    created_at = models.DateTimeField(auto_now_add=True)
    name = models.CharField(max_length=255, default="")  # Add unique name field

    voicenote_request = models.ForeignKey(
        VoiceNoteRequest,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="voicenotes"
    )

    def __str__(self):
        return f"{self.song.title} - {self.voice_part} ({self.uploader.username})"


class SongRequest(models.Model):
    """A visitor's request for lyrics and/or a voice note for a song."""

    REQUEST_TYPE_CHOICES = [
        ('lyrics', 'Lyrics'),
        ('voicenote', 'Voice note'),
        ('both', 'Lyrics and voice note'),
    ]

    VOICE_PART_CHOICES = [
        ('Soprano', 'Soprano'),
        ('Alto', 'Alto'),
        ('Tenor', 'Tenor'),
        ('Bass', 'Bass'),
        ('Other', 'Other'),
    ]

    STATUS_CHOICES = [
        ('new', 'New'),
        ('in_progress', 'In progress'),
        ('done', 'Done'),
    ]

    song_title = models.CharField(max_length=255)
    artist = models.CharField(max_length=255, blank=True)
    request_type = models.CharField(
        max_length=20, choices=REQUEST_TYPE_CHOICES, default='both'
    )
    voice_part = models.CharField(
        max_length=20, choices=VOICE_PART_CHOICES, blank=True
    )
    details = models.TextField(blank=True)
    requester_name = models.CharField(max_length=120, blank=True)
    requester_email = models.EmailField(blank=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='new')
    discord_sent = models.BooleanField(default=False)
    discord_error = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.song_title} — {self.get_request_type_display()}"


class ScoreSheet(models.Model):
    song = models.ForeignKey(Song, on_delete=models.CASCADE, related_name='scoresheets')
    file = models.FileField(upload_to='scoresheets/')
    file_type = models.CharField(max_length=20, choices=[
        ('musicxml', 'MusicXML'),
        ('pdf', 'PDF'),
        ('image', 'Image'),
        ('midi', 'MIDI'),
    ])
    uploaded_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)
    extracted_data = models.JSONField(null=True, blank=True)
    processed = models.BooleanField(default=False)
    error_message = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"Scoresheet for {self.song.title} ({self.get_file_type_display()})"

class Playlist(models.Model):
    """A rehearsal setlist: an ordered set of songs that can be shared as one link.

    Playlists can be created without an account so a section leader can build one
    and forward it immediately. Anonymous creators are remembered in the session;
    signed-in users own theirs.
    """

    name = models.CharField(max_length=255)
    description = models.TextField(blank=True)
    slug = models.SlugField(max_length=255, unique=True, blank=True)
    owner = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='playlists'
    )
    is_public = models.BooleanField(
        default=True, help_text="Public playlists can be opened by anyone with the link."
    )
    views = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-updated_at']

    def __str__(self):
        return self.name

    def get_absolute_url(self):
        return reverse('playlist_detail', args=[self.slug])

    @property
    def song_count(self):
        return self.items.count()

    @property
    def created_by(self):
        return self.owner.username if self.owner else 'A choir member'

    def save(self, *args, **kwargs):
        if not self.slug:
            base = slugify(self.name)[:200] or 'playlist'
            slug = base
            while Playlist.objects.filter(slug=slug).exists():
                slug = f'{base}-{uuid.uuid4().hex[:4]}'
            self.slug = slug
        super().save(*args, **kwargs)


class PlaylistItem(models.Model):
    playlist = models.ForeignKey(Playlist, on_delete=models.CASCADE, related_name='items')
    song = models.ForeignKey(Song, on_delete=models.CASCADE, related_name='playlist_items')
    position = models.PositiveIntegerField(default=0)
    added_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['position', 'id']
        unique_together = ('playlist', 'song')

    def __str__(self):
        return f"{self.playlist.name} — {self.song.title}"
