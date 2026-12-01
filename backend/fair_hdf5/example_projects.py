"""Current read-only library examples; personal copies are created explicitly."""

from copy import deepcopy

from .access import fail
from .catalog import CATALOG, SEED_DIR, demo
from .data_nodes import CSV_DEFAULTS
from .project_blueprint import editable_blueprint

EXAMPLE_CSV_FILENAME = "measurements.csv"


def example_csv():
    return (SEED_DIR / EXAMPLE_CSV_FILENAME).read_bytes()


def csv_example():
    name = "Example: CSV to HDF5"
    nodes = [
        {
            "id": "example_research_project",
            "type": "research_project",
            "label": "m4i Research Project (synthetic example)",
            "x": 40,
            "y": 500,
            "config": {
                **deepcopy(CATALOG["research_project"]["defaults"]),
                "project_name": "Synthetic CSV measurement study",
                "project_reference_id": "CSV-DEMO-001",
                "description": "Fictional research project for the CSV-to-HDF5 example; not a real acquisition record.",
                "start_date": "2026-01-01",
                "end_date": "2026-12-31",
            },
        },
        {
            "id": "csv_measurements",
            "type": "csv_source",
            "label": "Example CSV measurements",
            "x": 350,
            "y": 230,
            "config": {
                **deepcopy(CSV_DEFAULTS),
                "delimiter": ";",
                "decimal_separator": ",",
                "filename": EXAMPLE_CSV_FILENAME,
                "columns": ["time", "pressure", "sample"],
                "example_file": EXAMPLE_CSV_FILENAME,
            },
        },
    ]
    nodes.insert(
        0,
        {
            "id": "example_daq",
            "type": "daq",
            "label": "Example DAQ / Logger",
            "x": 40,
            "y": 230,
            "config": deepcopy(CATALOG["daq"]["defaults"]),
        },
    )
    edges = [
        {
            "id": "daq_generated_csv",
            "source": "example_daq",
            "target": "csv_measurements",
            "relation": "generated",
        }
    ]
    for index, (identifier, label, dtype, quantity, unit) in enumerate(
        [
            ("time", "Time", "float64", "time", "s"),
            ("pressure", "Pressure", "float64", "pressure", "Pa"),
            ("sample", "Sample name", "string", "sample identifier", "1"),
        ]
    ):
        nodes.append(
            {
                "id": identifier,
                "type": "dataset",
                "label": label,
                "x": 680,
                "y": 40 + index * 210,
                "config": {
                    **deepcopy(CATALOG["dataset"]["defaults"]),
                    "path": f"/data/{identifier}",
                    "dtype": dtype,
                    "shape": "0",
                    "quantity": quantity,
                    "unit": unit,
                },
            }
        )
        edges.append(
            {
                "id": f"csv_to_{identifier}",
                "source": "csv_measurements",
                "target": identifier,
                "relation": "provides_data",
                "kind": "data",
                "column_index": index,
            }
        )
    return {"name": name, "version": "0.1", "nodes": nodes, "edges": edges}


def bundled_examples():
    fan = demo()
    fan["name"] = "Example: Radial fan experiment"
    return [
        {
            "id": "radial-fan",
            "blueprint": fan,
            "description": "Explore an experiment workflow with sensors, metadata, HDF5 paths and validation. Copy this example to your projects to edit it.",
        },
        {
            "id": "csv-measurements",
            "blueprint": csv_example(),
            "description": "Explore DAQ → CSV data node → HDF5 datasets, including DCAT/PROV lineage and a standalone m4i Research Project exported as HDF5 metadata. Open the CSV Source, choose Load example CSV, then Build HDF5 with data. Data and project details are synthetic. Copy this example to your projects to edit it.",
        },
    ]


class ExampleService:
    def __init__(self, settings, catalog):
        self.settings, self.catalog = settings, catalog

    @staticmethod
    def summary(example):
        design = example["blueprint"]
        return {
            "id": example["id"],
            "name": design["name"],
            "description": example["description"],
            "node_count": len(design["nodes"]),
            "edge_count": len(design["edges"]),
        }

    def list(self):
        return [self.summary(example) for example in bundled_examples()]

    def get(self, identifier):
        example = next((e for e in bundled_examples() if e["id"] == identifier), None)
        if example is None:
            fail(404, "example_not_found", "Example not found.")
        return self.summary(example) | {
            "blueprint": editable_blueprint(example["blueprint"], self.settings, self.catalog)
        }
