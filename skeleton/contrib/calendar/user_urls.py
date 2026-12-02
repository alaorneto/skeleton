from django.urls import path

from . import feed

# Data endpoints for calendar clients only (#1111): ``text/calendar``, authenticated by the token.
app_name = "skeleton_calendar_me"
urlpatterns = [
    path("feed/<str:token>.ics", feed.feed, name="feed"),
    path("calendar-feed/<str:token>.ics", feed.calendar_feed, name="calendar-feed"),
]
