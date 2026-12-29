# The robots' own Discord bots on a hosted service (ADR-022). Everything they
# need comes from variables: LEAGUE_DISCORD_CHANNELS, LEAGUE_DISCORD_OWNER_ID and
# one LEAGUE_DISCORD_BOT_<NAME> per robot. Nothing here is a secret.
FROM python:3.13-slim
WORKDIR /app
COPY league_harness league_harness
COPY docs/assets/robots docs/assets/robots
USER nobody
CMD ["python", "-m", "league_harness.cli", "bots", "--copy", "hosted"]
