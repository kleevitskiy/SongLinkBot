FROM telegrambotimage:latest
ADD SongLinkBot.py /
COPY log_setup.py /
COPY config.py clients.py handlers.py resolver.py /
ADD WelcomeMessageShort.md /
ENTRYPOINT [ "python", "./SongLinkBot.py"]
