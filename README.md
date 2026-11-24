# Pepper greeter

Pepper greets each person who comes within about a metre of it. It says a short hello with its own
hello gesture, and its eyes turn green while it speaks. Someone nearer than 80 cm gets the words
alone, with no arm gesture. It greets each person once per run and
waits at least 10 seconds between two greetings. It never drives its base.

## What it runs on

- SoftBank Pepper 1.8.

Pepper finds people with its own cameras and people perception, on the robot. This computer's
camera and microphone are never used.

## Before you run it

- Give Pepper room to move its arms.
- Pepper wakes up and stands when the app starts, and goes to its rest posture when it stops.

## Run it from Robot App Store

Find Pepper greeter in Discover, install it, choose your Pepper, and click Run. Walk up to Pepper.

## Run it from a terminal

```
monorobot pull grand-wizard-create/pepper-greeter
monorobot robot bind softbank_pepper --kwarg ip=<Pepper's address>
monorobot start pepper-greeter
```

## Stop it

It runs until you stop it. In Robot App Store, press Space or Esc: Pepper stops at once and goes
limp, so give it room. In a terminal, press Ctrl+C: Pepper finishes its sentence, then goes to its
rest posture.

## License

Apache License 2.0. See `LICENSE`.
