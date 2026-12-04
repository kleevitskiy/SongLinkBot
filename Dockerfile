FROM telegrambotimage:latest
ADD SongLinkBot.py /
COPY log_setup.py /
COPY config.py clients.py handlers.py resolver.py cache.py scheduling.py /
ADD WelcomeMessageShort.md /
ENTRYPOINT [ "python", "./SongLinkBot.py"]
