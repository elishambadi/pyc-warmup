from django.urls import path
from .views import home, song_detail, save_lyrics, add_song, save_mp3, add_mp3, add_note, add_reference, sync_lyrics, save_timestamp, generate_lrc, delete_timestamp, edit_song, landing, composer_list, composer_detail, upload_scoresheet, scoresheet_detail, delete_scoresheet, song_immersive, youtube_sync, youtube_timestamps, like_song
from . import views

urlpatterns = [
    path('songs/', home, name="song_list"),
    path('home/', landing, name='landing'),
    path('composers/', composer_list, name='composer_list'),
    path('composers/<slug:slug>/', composer_detail, name='composer_detail'),
    path('songs/<slug:slug>/', song_detail, name="song_detail"),

    # Immersive practice (YouTube + follow-along lyrics) and trainer sync studio
    path('songs/<slug:slug>/immersive/sync/', youtube_sync, name='youtube_sync'),
    path('songs/<slug:slug>/immersive/', song_immersive, name='song_immersive'),
    path('songs/<slug:slug>/youtube-timestamps/', youtube_timestamps, name='youtube_timestamps'),
    path('songs/<slug:slug>/like/', like_song, name='like_song'),

    # Playlists (rehearsal setlists)
    path('playlists/', views.playlist_list, name='playlist_list'),
    path('playlists/create/', views.playlist_create, name='playlist_create'),
    path('playlists/mine/', views.playlist_mine, name='playlist_mine'),
    path('playlists/<int:playlist_id>/add-song/', views.playlist_add_song, name='playlist_add_song'),
    path('playlists/<int:playlist_id>/remove-song/', views.playlist_remove_song, name='playlist_remove_song'),
    path('playlists/<int:playlist_id>/move-song/', views.playlist_move_song, name='playlist_move_song'),
    path('playlists/<int:playlist_id>/visibility/', views.playlist_visibility, name='playlist_visibility'),
    path('playlists/<int:playlist_id>/delete/', views.playlist_delete, name='playlist_delete'),
    path('playlists/<slug:slug>/', views.playlist_detail, name='playlist_detail'),
    path('songs/<slug:song_slug>/scoresheet/', upload_scoresheet, name='upload_scoresheet'),
    path('scoresheet/<int:scoresheet_id>/', scoresheet_detail, name='scoresheet_detail'),
    path('scoresheet/<int:scoresheet_id>/delete/', delete_scoresheet, name='delete_scoresheet'),
    path('add-song/', add_song, name='add_song'),
    path('edit-song/<int:song_id>/', edit_song, name='edit_song'),

    path('song/<int:song_id>/save-lyrics/', save_lyrics, name='save_lyrics'),
    path('save-mp3/', save_mp3, name='save_mp3'),
    path('song/<int:song_id>/add-mp3/', add_mp3, name='add_mp3'),
    path('song/<int:song_id>/add-note/', add_note, name='add_note'),
    path('song/<int:song_id>/add-reference/', add_reference, name='add_reference'),
    path('lyric-line/<int:line_id>/comments/', views.lyric_line_comments, name='lyric_line_comments'),

    path('song/<slug:song_slug>/upload-voicenote/', views.upload_voicenote, name='upload_voicenote'),
    path('song/<slug:song_slug>/delete-voicenote/<int:voicenote_id>/', views.delete_voicenote, name='delete_voicenote'),
    path('song/<slug:song_slug>/approve-voicenote/<int:voicenote_id>/', views.approve_voicenote, name='approve_voicenote'),

    # Lyrics Syncing
    path("sync/<int:song_id>/", sync_lyrics, name="sync-lyrics"),
    path("save-timestamp/", save_timestamp, name="save-timestamp"),
    path("delete-timestamp/", delete_timestamp, name="delete-timestamp"),
    path("generate_lrc/<int:song_id>/", generate_lrc, name="generate-lrc"),
    path('delete-lyric/<int:lyric_id>/', views.delete_lyric, name='delete-lyric'),
    path('sync-mp3/<int:mp3_id>/', views.sync_lyrics, name='sync-mp3'),

    path('comments/<int:comment_id>/like/', views.like_comment, name='like_comment'),
    path('comments/<int:comment_id>/dislike/', views.dislike_comment, name='dislike_comment'),
    path('comments/<int:comment_id>/reply/', views.reply_comment, name='reply_comment'),
    path('add_song_comment/<int:song_id>/', views.add_song_comment, name='add_song_comment'),

    path('delete-song/<int:song_id>/', views.delete_song, name='delete-song'),
    path('delete-mp3/<int:mp3_id>/', views.delete_mp3, name='delete-mp3'),

    # Comments
    path('song/<slug:song_slug>/add-comment/', views.add_comment, name='add_comment'),
    path('comment/<int:comment_id>/delete/', views.delete_comment, name='delete_comment'),
    path('comment/<int:comment_id>/like/', views.like_comment, name='like_comment'),

    # VoiceNote requests
    path('voicenote-request/new/', views.add_voicenote_request, name='add_voicenote_request'),
    path('submit-voicenotes/', views.upload_voicenotes_for_request, name='upload_voicenotes_for_request'),

    # Public song requests (lyrics / voice notes)
    path('request-song/', views.request_song, name='request_song'),

]
