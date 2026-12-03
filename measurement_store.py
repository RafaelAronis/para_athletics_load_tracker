import sqlite3
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory

from openpyxl import Workbook


COLUMNS = (
    "timestamp", "elapsed", "adc", "voltage", "force", "filtered_voltage", "cutoff_hz",
    "filtered_adc", "grip_height_cm", "zero_adc", "sensitivity", "distance_mm", "height_mode",
)
HEADERS = (
    "Local timestamp", "Elapsed time (s)", "ADC count", "Voltage (V)", "Force (N)",
    "Filtered voltage (V)", "Digital cutoff (Hz)", "Filtered ADC count", "Grip height (cm)",
    "Zero ADC count", "Sensitivity (ADC / N m)", "New sensor reading (mm)", "Grip height mode",
)


class MeasurementStore:
    def __init__(self):
        self.directory = TemporaryDirectory(prefix="para-athletics-")
        self.path = Path(self.directory.name) / "recording.sqlite3"
        self.writer = sqlite3.connect(self.path, check_same_thread=False)
        self.writer.execute("PRAGMA journal_mode=WAL")
        self.writer.execute("CREATE TABLE readings (id INTEGER PRIMARY KEY, generation INTEGER, "
                            "timestamp TEXT, elapsed REAL, adc INTEGER, voltage REAL, force REAL, "
                            "filtered_voltage REAL, cutoff_hz REAL, filtered_adc REAL, "
                            "grip_height_cm REAL, zero_adc REAL, sensitivity REAL, distance_mm INTEGER, height_mode TEXT)")
        self.writer.execute("CREATE INDEX recording_time ON readings(generation, elapsed)")
        self.writer.commit()

    def append(self, generation, rows):
        if not rows:
            return
        with self.writer:
            self.writer.executemany("INSERT OR IGNORE INTO readings VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                                    [(row[0], generation, *row[1:]) for row in rows])

    def history(self, generation, maximum_id, start, end, limit=2400):
        with sqlite3.connect(self.path) as reader:
            clause = "generation = ? AND id <= ? AND elapsed >= ? AND elapsed <= ?"
            parameters = (generation, maximum_id, start, end)
            total = reader.execute(f"SELECT COUNT(*) FROM readings WHERE {clause}", parameters).fetchone()[0]
            cursor = reader.execute(f"SELECT id, {', '.join(COLUMNS)} FROM readings WHERE {clause} ORDER BY elapsed", parameters)
            bucket_size = max(1, (total + limit // 10 - 1) // (limit // 10))
            result = []
            while bucket := cursor.fetchmany(bucket_size):
                candidates = {0, len(bucket) - 1}
                for column in (3, 4, 5, 6):
                    valid = [index for index, row in enumerate(bucket) if row[column] is not None]
                    if valid:
                        candidates.add(min(valid, key=lambda index: bucket[index][column]))
                        candidates.add(max(valid, key=lambda index: bucket[index][column]))
                result.extend(bucket[index] for index in sorted(candidates))
        return result

    def export(self, output_directory, generation, maximum_id):
        output_directory.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(self.path) as reader:
            bounds = reader.execute("SELECT MIN(timestamp), MAX(timestamp), COUNT(*) FROM readings "
                                    "WHERE generation = ? AND id <= ?", (generation, maximum_id)).fetchone()
            if bounds[2] == 0:
                raise ValueError("There are no recorded samples to save.")
            start, end = [datetime.fromisoformat(value).strftime("%m-%d-%Y_%H%M%S") for value in bounds[:2]]
            stem = f"test_{start}_{end}"
            index = 1
            while True:
                suffix = "" if index == 1 else f"_{index}"
                path = output_directory / f"{stem}{suffix}.xlsx"
                try:
                    stream = path.open("xb")
                    break
                except FileExistsError:
                    index += 1
            book = Workbook(write_only=True)
            sheet = None
            try:
                cursor = reader.execute(f"SELECT {', '.join(COLUMNS)} FROM readings "
                                        "WHERE generation = ? AND id <= ? ORDER BY id", (generation, maximum_id))
                for row_index, row in enumerate(cursor):
                    if row_index % 1_048_575 == 0:
                        number = row_index // 1_048_575 + 1
                        sheet = book.create_sheet("Measurements" if number == 1 else f"Measurements {number}")
                        sheet.freeze_panes = "B2"
                        for column in "ABCDEFGHIJKLM":
                            sheet.column_dimensions[column].width = 24 if column != "A" else 36
                        sheet.append(HEADERS)
                    sheet.append(row)
                with stream:
                    book.save(stream)
            except BaseException:
                stream.close()
                path.unlink(missing_ok=True)
                raise
        return path

    def close(self):
        self.writer.close()
        self.directory.cleanup()
