# Weather Station Data Checker

A Python command-line tool that checks weather-station data for missing readings,
duplicate timestamps, suspicious measurements, and GPS metadata issues. It runs
locally and generates a CSV of findings and an HTML report.

## Run on Windows

    py checker.py "C:\path\to\data_pack"

## Run the tests

    py -m unittest discover -s tests -v

The 25 tests use synthetic data and cover data validation, interactive review,
and report generation.
