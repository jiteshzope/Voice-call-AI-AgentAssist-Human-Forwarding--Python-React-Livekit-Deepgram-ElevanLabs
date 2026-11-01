from livekit.agents import cli

from app.workers.voice_agent.agent import build_server

if __name__ == "__main__":
    cli.run_app(build_server())
