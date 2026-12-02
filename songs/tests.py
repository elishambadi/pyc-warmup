import json
from pathlib import Path
from tempfile import TemporaryDirectory

from django.contrib.auth.models import User
from django.test import Client, SimpleTestCase, TestCase

from .models import LyricLine, Playlist, Song, SongLike, YouTubeTimestamp
from .musicxml import extract_voicenotes_from_musicxml


class MusicXMLExtractionTests(TestCase):
		def test_extracts_parts_notes_and_lyrics(self):
				xml_content = """<?xml version=\"1.0\" encoding=\"UTF-8\"?>
<score-partwise version=\"3.1\">
	<part-list>
		<score-part id=\"P1\"><part-name>Soprano</part-name></score-part>
		<score-part id=\"P2\"><part-name>Alto</part-name></score-part>
	</part-list>
	<part id=\"P1\">
		<measure number=\"1\">
			<attributes><divisions>4</divisions></attributes>
			<note>
				<pitch><step>C</step><octave>4</octave></pitch>
				<duration>4</duration>
				<lyric><text>La</text></lyric>
			</note>
			<note>
				<rest/>
				<duration>4</duration>
			</note>
		</measure>
	</part>
	<part id=\"P2\">
		<measure number=\"1\">
			<attributes><divisions>4</divisions></attributes>
			<note>
				<pitch><step>E</step><alter>-1</alter><octave>4</octave></pitch>
				<duration>8</duration>
			</note>
		</measure>
	</part>
</score-partwise>
"""

				with TemporaryDirectory() as temp_dir:
						xml_path = Path(temp_dir) / "sample.musicxml"
						xml_path.write_text(xml_content, encoding="utf-8")
						result = extract_voicenotes_from_musicxml(xml_path)

				self.assertIn("Soprano", result)
				self.assertIn("Alto", result)
				self.assertEqual(len(result["Soprano"]), 2)
				self.assertEqual(len(result["Alto"]), 1)

				first_soprano_note = result["Soprano"][0]
				self.assertFalse(first_soprano_note.is_rest)
				self.assertEqual(first_soprano_note.lyric, "La")
				self.assertEqual(first_soprano_note.measure, 1)
				self.assertAlmostEqual(first_soprano_note.duration_quarter, 1.0)
				self.assertEqual(first_soprano_note.midi, 60)

				second_soprano_note = result["Soprano"][1]
				self.assertTrue(second_soprano_note.is_rest)

				alto_note = result["Alto"][0]
				self.assertEqual(alto_note.step, "E")
				self.assertEqual(alto_note.alter, -1)
				self.assertEqual(alto_note.midi, 63)


class SongRequestTests(TestCase):
    def post_request(self, **overrides):
        data = {
            'song_title': 'Way Maker',
            'artist': 'Sinach',
            'request_type': 'both',
            'voice_part': 'Soprano',
            'details': 'The live version please.',
            'requester_name': 'Ada',
            'requester_email': 'ada@example.com',
        }
        data.update(overrides)
        return self.client.post(
            '/request-song/',
            data,
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
            HTTP_ACCEPT='application/json',
        )

    def test_valid_request_is_stored_and_sent(self):
        from unittest.mock import patch
        from .models import SongRequest

        with patch('songs.views.send_song_request', return_value=(True, '')) as sender:
            response = self.post_request()

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()['success'])
        song_request = SongRequest.objects.get()
        self.assertEqual(song_request.song_title, 'Way Maker')
        self.assertTrue(song_request.discord_sent)
        sender.assert_called_once_with(song_request)

    def test_missing_title_is_rejected(self):
        from .models import SongRequest

        response = self.post_request(song_title='')

        self.assertEqual(response.status_code, 400)
        self.assertFalse(response.json()['success'])
        self.assertIn('song_title', response.json()['errors'])
        self.assertFalse(SongRequest.objects.exists())

    def test_honeypot_submission_is_ignored(self):
        from .models import SongRequest

        response = self.post_request(website='https://spam.example')

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()['success'])
        self.assertFalse(SongRequest.objects.exists())

    def test_get_is_not_allowed(self):
        response = self.client.get('/request-song/')

        self.assertEqual(response.status_code, 405)

    def test_discord_payload_has_no_mention_pings(self):
        from .discord import build_song_request_payload
        from .models import SongRequest

        song_request = SongRequest.objects.create(
            song_title='Test @everyone',
            request_type='lyrics',
        )
        payload = build_song_request_payload(song_request)

        self.assertEqual(payload['allowed_mentions'], {'parse': []})
        self.assertEqual(payload['embeds'][0]['title'], '🎵 New song request')


class PlaylistTests(TestCase):
    def setUp(self):
        self.song = Song.objects.create(title="Way Maker", lyrics="You are here")
        self.other_song = Song.objects.create(title="Great Are You Lord", lyrics="It's your breath")

    def create_playlist(self, client, name="Sunday rehearsal"):
        return client.post('/playlists/create/', {'name': name}, HTTP_X_REQUESTED_WITH='XMLHttpRequest')

    def test_guest_can_create_playlist_and_add_song(self):
        response = self.create_playlist(self.client)
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertTrue(payload['success'])

        playlist = Playlist.objects.get()
        self.assertIsNone(playlist.owner)

        add = self.client.post(
            f'/playlists/{playlist.id}/add-song/',
            {'song_id': self.song.id},
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        self.assertEqual(add.status_code, 200)
        self.assertTrue(add.json()['created'])
        self.assertEqual(playlist.song_count, 1)

        detail = self.client.get(playlist.get_absolute_url())
        self.assertContains(detail, "Way Maker")

    def test_another_session_cannot_edit_a_guest_playlist(self):
        self.create_playlist(self.client)
        playlist = Playlist.objects.get()

        stranger = Client()
        response = stranger.post(
            f'/playlists/{playlist.id}/add-song/',
            {'song_id': self.song.id},
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        self.assertEqual(response.status_code, 403)
        self.assertEqual(playlist.song_count, 0)

    def test_signed_in_owner_can_edit_from_any_device(self):
        user = User.objects.create_user('singer', 'singer@example.com', 'secret-pass-123')
        self.client.force_login(user)
        response = self.create_playlist(self.client)
        playlist = Playlist.objects.get()
        self.assertEqual(playlist.owner, user)

        second_device = Client()
        second_device.force_login(user)
        add = second_device.post(
            f'/playlists/{playlist.id}/add-song/',
            {'song_id': self.other_song.id},
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        self.assertEqual(add.status_code, 200)

    def test_private_playlist_is_hidden_from_others(self):
        self.create_playlist(self.client)
        playlist = Playlist.objects.get()
        self.client.post(
            f'/playlists/{playlist.id}/visibility/',
            {'is_public': '0'},
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        playlist.refresh_from_db()
        self.assertFalse(playlist.is_public)

        stranger = Client()
        self.assertEqual(stranger.get(playlist.get_absolute_url()).status_code, 404)
        self.assertEqual(self.client.get(playlist.get_absolute_url()).status_code, 200)

    def test_move_song_reorders_the_setlist(self):
        self.create_playlist(self.client)
        playlist = Playlist.objects.get()
        for song in (self.song, self.other_song):
            self.client.post(
                f'/playlists/{playlist.id}/add-song/',
                {'song_id': song.id},
                HTTP_X_REQUESTED_WITH='XMLHttpRequest',
            )

        self.client.post(
            f'/playlists/{playlist.id}/move-song/',
            {'song_id': self.other_song.id, 'direction': 'up'},
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        ordered = list(playlist.items.values_list('song__title', flat=True))
        self.assertEqual(ordered, ["Great Are You Lord", "Way Maker"])

    def test_remove_song_updates_the_setlist(self):
        self.create_playlist(self.client)
        playlist = Playlist.objects.get()
        self.client.post(
            f'/playlists/{playlist.id}/add-song/',
            {'song_id': self.song.id},
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        response = self.client.post(
            f'/playlists/{playlist.id}/remove-song/',
            {'song_id': self.song.id},
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        self.assertEqual(response.json()['song_count'], 0)
        self.assertEqual(playlist.song_count, 0)

    def test_my_playlists_endpoint_reports_whether_song_is_included(self):
        self.create_playlist(self.client)
        playlist = Playlist.objects.get()
        self.client.post(
            f'/playlists/{playlist.id}/add-song/',
            {'song_id': self.song.id},
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )

        payload = self.client.get('/playlists/mine/', {'song_id': self.song.id}).json()
        self.assertEqual(len(payload['playlists']), 1)
        self.assertTrue(payload['playlists'][0]['contains_song'])


class YouTubeIdTests(SimpleTestCase):
    def test_extracts_common_url_shapes(self):
        from .youtube import extract_youtube_id

        cases = {
            'https://www.youtube.com/watch?v=gksBXfEiGw0': 'gksBXfEiGw0',
            'https://youtu.be/gksBXfEiGw0': 'gksBXfEiGw0',
            'https://www.youtube.com/embed/gksBXfEiGw0?start=12': 'gksBXfEiGw0',
            'https://m.youtube.com/watch?v=gksBXfEiGw0&t=30s': 'gksBXfEiGw0',
            'https://www.youtube.com/shorts/gksBXfEiGw0': 'gksBXfEiGw0',
            'gksBXfEiGw0': 'gksBXfEiGw0',
        }
        for url, expected in cases.items():
            self.assertEqual(extract_youtube_id(url), expected, url)

    def test_rejects_non_youtube_links(self):
        from .youtube import extract_youtube_id

        for url in ('', None, 'https://vimeo.com/12345', 'https://youtube.com/', 'not a url'):
            self.assertEqual(extract_youtube_id(url), '', repr(url))


class YouTubeSyncTests(TestCase):
    def setUp(self):
        self.trainer = User.objects.create_user(
            'trainer', 'trainer@example.com', 'secret-pass-123', is_staff=True
        )
        self.member = User.objects.create_user(
            'singer', 'singer@example.com', 'secret-pass-123'
        )
        self.song = Song.objects.create(
            title='We shall walk in peace',
            lyrics='<p>Line one</p>',
            youtube_link='https://www.youtube.com/watch?v=gksBXfEiGw0',
        )
        self.lines = [
            LyricLine.objects.create(song=self.song, text=f'Line {index}', order=index)
            for index in range(3)
        ]

    def post_timestamp(self, line, timestamp, song=None):
        return self.client.post(
            f'/songs/{(song or self.song).slug}/youtube-timestamps/',
            data=json.dumps({'line_id': line.id, 'timestamp': timestamp}),
            content_type='application/json',
        )

    def test_immersive_page_shows_video_and_lyrics(self):
        response = self.client.get(f'/songs/{self.song.slug}/immersive/')

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'gksBXfEiGw0')
        self.assertContains(response, 'Line 0')
        self.assertContains(response, 'Not timed')

    def test_immersive_page_includes_saved_timings(self):
        YouTubeTimestamp.objects.create(
            song=self.song, lyric_line=self.lines[1], timestamp=12.5
        )

        response = self.client.get(f'/songs/{self.song.slug}/immersive/')

        self.assertContains(response, 'data-time="12.500"')
        self.assertContains(response, '1/3')

    def test_immersive_redirects_when_song_has_no_video(self):
        song = Song.objects.create(title='No video', lyrics='words')

        response = self.client.get(f'/songs/{song.slug}/immersive/')

        self.assertEqual(response.status_code, 302)
        self.assertIn(f'/songs/{song.slug}/', response['Location'])

    def test_sync_studio_requires_a_trainer(self):
        url = f'/songs/{self.song.slug}/immersive/sync/'

        self.assertEqual(self.client.get(url).status_code, 302)

        self.client.force_login(self.member)
        self.assertEqual(self.client.get(url).status_code, 302)

        self.client.force_login(self.trainer)
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Stamp line')
        self.assertContains(response, 'data-line-id="%s"' % self.lines[0].id)

    def test_trainer_can_create_and_update_a_timestamp(self):
        self.client.force_login(self.trainer)

        response = self.post_timestamp(self.lines[0], 4.25)
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()['created'])
        timing = YouTubeTimestamp.objects.get()
        self.assertEqual(timing.timestamp, 4.25)

        response = self.post_timestamp(self.lines[0], 8.5)
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.json()['created'])
        self.assertEqual(YouTubeTimestamp.objects.get().timestamp, 8.5)

    def test_guest_cannot_save_a_timestamp(self):
        response = self.post_timestamp(self.lines[0], 4.25)

        self.assertEqual(response.status_code, 403)
        self.assertFalse(YouTubeTimestamp.objects.exists())

    def test_signed_in_member_cannot_save_a_timestamp(self):
        self.client.force_login(self.member)

        response = self.post_timestamp(self.lines[0], 4.25)

        self.assertEqual(response.status_code, 403)
        self.assertFalse(YouTubeTimestamp.objects.exists())

    def test_timestamp_must_belong_to_the_same_song(self):
        self.client.force_login(self.trainer)
        other_song = Song.objects.create(
            title='Other song', lyrics='words',
            youtube_link='https://www.youtube.com/watch?v=7reR8i2D_2w',
        )
        other_line = LyricLine.objects.create(song=other_song, text='Elsewhere', order=0)

        response = self.post_timestamp(other_line, 1.0)

        self.assertEqual(response.status_code, 404)
        self.assertFalse(YouTubeTimestamp.objects.exists())

    def test_rejects_invalid_timestamps(self):
        self.client.force_login(self.trainer)

        for value in (-1, 'NaN', 'nope', 10 ** 9):
            response = self.post_timestamp(self.lines[0], value)
            self.assertEqual(response.status_code, 400, value)

        self.assertFalse(YouTubeTimestamp.objects.exists())

    def test_delete_removes_a_timestamp(self):
        self.client.force_login(self.trainer)
        YouTubeTimestamp.objects.create(song=self.song, lyric_line=self.lines[0], timestamp=3)

        response = self.client.delete(
            f'/songs/{self.song.slug}/youtube-timestamps/',
            data=json.dumps({'line_id': self.lines[0].id}),
            content_type='application/json',
        )

        self.assertEqual(response.status_code, 200)
        self.assertFalse(YouTubeTimestamp.objects.exists())

    def test_shift_moves_every_timestamp_and_clamps_at_zero(self):
        self.client.force_login(self.trainer)
        YouTubeTimestamp.objects.create(song=self.song, lyric_line=self.lines[0], timestamp=1)
        YouTubeTimestamp.objects.create(song=self.song, lyric_line=self.lines[1], timestamp=10)

        response = self.client.post(
            f'/songs/{self.song.slug}/youtube-timestamps/',
            data=json.dumps({'shift': -2}),
            content_type='application/json',
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            list(YouTubeTimestamp.objects.order_by('lyric_line__order').values_list('timestamp', flat=True)),
            [0.0, 8.0],
        )

    def test_clear_removes_every_timestamp(self):
        self.client.force_login(self.trainer)
        YouTubeTimestamp.objects.create(song=self.song, lyric_line=self.lines[0], timestamp=1)

        response = self.client.post(
            f'/songs/{self.song.slug}/youtube-timestamps/',
            data=json.dumps({'clear': True}),
            content_type='application/json',
        )

        self.assertEqual(response.status_code, 200)
        self.assertFalse(YouTubeTimestamp.objects.exists())

    def test_saving_requires_a_youtube_link(self):
        self.client.force_login(self.trainer)
        song = Song.objects.create(title='No video', lyrics='words')
        line = LyricLine.objects.create(song=song, text='A line', order=0)

        response = self.post_timestamp(line, 2.0, song=song)

        self.assertEqual(response.status_code, 400)


class ImmersiveEntryPointTests(TestCase):
    def setUp(self):
        self.song = Song.objects.create(
            title='He leadeth me',
            lyrics='<p>He leadeth me</p>',
            youtube_link='https://www.youtube.com/watch?v=kPYplxmxd7k',
        )
        self.trainer = User.objects.create_user(
            'trainer2', 'trainer2@example.com', 'secret-pass-123', is_staff=True
        )

    def test_song_page_links_to_immersive_mode(self):
        response = self.client.get(f'/songs/{self.song.slug}/')

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, f'/songs/{self.song.slug}/immersive/')

    def test_trainer_sees_sync_link_on_the_song_page(self):
        self.client.force_login(self.trainer)
        response = self.client.get(f'/songs/{self.song.slug}/')

        self.assertContains(response, f'/songs/{self.song.slug}/immersive/sync/')

    def test_trainer_sees_sync_button_in_immersive_header(self):
        self.client.force_login(self.trainer)
        response = self.client.get(f'/songs/{self.song.slug}/immersive/')

        self.assertContains(response, 'Sync lyrics')
        self.assertContains(response, f'/songs/{self.song.slug}/immersive/sync/')


class ImmersiveLikeTests(TestCase):
    def setUp(self):
        self.song = Song.objects.create(
            title='We shall walk in peace',
            lyrics='<p>Line one</p>',
            youtube_link='https://www.youtube.com/watch?v=gksBXfEiGw0',
        )
        for title, video in (
            ('Vilindini', '7reR8i2D_2w'),
            ('He leadeth me', 'kPYplxmxd7k'),
            ('Great Are You Lord', 'dQw4w9WgXcQ'),
        ):
            Song.objects.create(
                title=title, lyrics='words',
                youtube_link=f'https://www.youtube.com/watch?v={video}',
            )
        self.no_video = Song.objects.create(title='No video yet', lyrics='words')

    def like_url(self, song=None):
        return f'/songs/{(song or self.song).slug}/like/'

    def test_like_requires_post(self):
        response = self.client.get(self.like_url())

        self.assertEqual(response.status_code, 405)

    def test_guest_like_is_idempotent_and_sets_a_device_cookie(self):
        first = self.client.post(self.like_url())
        self.assertEqual(first.status_code, 200)
        self.assertTrue(first.json()['created'])
        self.assertEqual(first.json()['likes'], 1)
        self.assertIn('device_id', first.cookies)

        second = self.client.post(self.like_url())
        self.assertFalse(second.json()['created'])
        self.assertEqual(second.json()['likes'], 1)

        self.assertEqual(SongLike.objects.count(), 1)
        self.song.refresh_from_db()
        self.assertEqual(self.song.likes, 1)

    def test_authenticated_like_is_recorded_against_the_user(self):
        user = User.objects.create_user('liker', 'liker@example.com', 'secret-pass-123')
        self.client.force_login(user)

        first = self.client.post(self.like_url())
        second = self.client.post(self.like_url())

        self.assertTrue(first.json()['created'])
        self.assertFalse(second.json()['created'])
        self.assertEqual(first.json()['likes'], 1)
        self.assertEqual(SongLike.objects.get().user, user)

    def test_immersive_page_shows_like_and_three_suggestions(self):
        response = self.client.get(f'/songs/{self.song.slug}/immersive/')

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Did you like this??')
        self.assertContains(response, self.like_url())
        for song in Song.objects.exclude(id__in=[self.song.id, self.no_video.id]):
            self.assertContains(response, f'/songs/{song.slug}/immersive/')
        self.assertNotContains(response, f'/songs/{self.no_video.slug}/immersive/')

    def test_immersive_page_remembers_a_guest_like(self):
        self.client.post(self.like_url())

        response = self.client.get(f'/songs/{self.song.slug}/immersive/')

        self.assertContains(response, 'is-liked')
        self.assertContains(response, 'Liked')
