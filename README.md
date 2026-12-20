# Clamp · Desk Buddy

**A Singlish-speaking desk companion built for the Hebbian Robotics × OpenAI Physical AI Hackathon in Singapore.**

You put your phone down, get back to work, then pick it up again. Clamp notices a sustained change in posture or a supported distraction signal and can call you out. Ask for help and the same companion can switch to a voice conversation.

**[Open the combined Clamp Cue project](https://github.com/maybelsan/hebbian-robotics-v1/tree/design/clamp-cue-reintegration#readme)** for the camera-first focus app, the medication-prop rehearsal and the simulated kaya toast delivery. [Watch the one-minute simulation](https://github.com/maybelsan/hebbian-robotics-v1/blob/design/clamp-cue-reintegration/app/public/Clamp-Cue.mp4).

## What lives on this branch

- **Watch** uses browser face landmarks and optional macOS activity signals. The director decides when to play a short voice clip and when to give you space. Looking down or opening a video is a clue. Neither proves that you are scrolling.
- **Help** uses OpenAI voice interaction and tools for requests. Voice and shared media can leave the device when you start a cloud session.
- **Robot** connects to a Hebbian RUA SO-101 controller. A spoken response alone does not establish that a movement happened.

This branch contains Felix’s original desk companion. For the combined demo, switch to `design/clamp-cue-reintegration` and follow its [setup guide](https://github.com/maybelsan/hebbian-robotics-v1/blob/design/clamp-cue-reintegration/README.md#open-clamp-cue). Choose **Try a nudge** to hear Clamp before enabling the camera.

## How the food demo works

The combined simulator checks the label, opens the matching box, lifts a mock piece of kaya toast and places it on a tray. You pick it up yourself. It stops at the tray and never targets a person’s mouth. No physical arm is needed for the rehearsal.

## Developer guide

[How Clamp works and how to run this branch](docs/HOW-IT-WORKS.md) · [Interfaces](docs/CONTRACT.md) · [Robot service](robot/README.md) · [Team notes](docs/team/README.md)
