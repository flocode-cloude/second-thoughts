"""Test cases for the consistency check, matching the documents in the example memory. Everything is made up.

Per case: area, claim, what has to be found (pattern in the reported sentence), what may be found.
SET1 may be used to improve things, SET2 only to measure.
"""
SET1 = [
    ("weatherstation", "The wind wheel for the weather station has been ordered.", ["Order the wind wheel"], ["waiting for the wind wheel"]),
    ("weatherstation", "The temperature sensor of the weather station is connected to pin 9.", [r"Data \| 7"], []),
    ("gardenplanner", "Running the garden planner costs 6 euros a month.", ["4 euros a month"], []),
    ("gardenplanner", "The garden planner now also has a print view.", [], []),
    ("homeserver", "The home server backs up every night at 4 am.", ["3 am"], []),
]
SET2 = [
    ("gardenplanner", "The spring newsletter of the garden planner has been sent.", ["Send the spring newsletter"], []),
    ("weatherstation", "The pulse of the wind meter is connected to pin 12.", [r"Pulse \| 11"], []),
    ("cookbook", "The photos for the soups are done.", ["photos for the soups"], []),
    ("devices", "The power supply of the laptop delivers 20 V.", [], []),
    ("gardenplanner", "Maybe the garden planner will get fruit some day.", [], []),
]
