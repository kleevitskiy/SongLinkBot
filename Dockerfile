FROM telegrambotimage:latest
ADD SongLinkBot.py /
COPY log_setup.py /
ADD WelcomeMessageShort.md /
ENTRYPOINT [ "python", "./SongLinkBot.py"]
