"""DCAT dataset/distribution semantics and declared equipment-to-data lineage."""

import io
import json
import tempfile
from copy import deepcopy

import h5py
from fair_hdf5.application import create_app
from fair_hdf5.errors import DesignError
from fair_hdf5.example_projects import csv_example, example_csv
from fair_hdf5.hdf5 import STRUCTURAL_PREDICATES, _rdf_statement_key
from fair_hdf5.project_blueprint import editable_blueprint
from fair_hdf5.provenance import CSV_MEDIA_TYPE, node_iri
from fair_hdf5.semantic import rdf_from_hdf5
from fair_hdf5.services import CatalogService, DesignService
from fair_hdf5.settings import Settings
from fair_hdf5.vocabulary import DCAT, H5, META, PROV
from fastapi.testclient import TestClient
from rdflib import RDF, Graph, Literal, URIRef
from rdflib.compare import isomorphic
from rdflib.namespace import DCTERMS, RDFS, XSD
from support import CatalogTestCase, authenticated_client


class ProvenanceTests(CatalogTestCase):
    def setUp(self):
        super().setUp()
        self.settings = Settings(_env_file=None)
        self.service = DesignService(self.settings)
        self.design = csv_example()

    def graph(self, design=None):
        return Graph().parse(data=self.service.rdf(design or self.design), format="turtle")

    def test_readable_statement_names_preserve_existing_attributes(self):
        graph = Graph()
        predicate = URIRef("https://example.org/custom#reading")
        graph.bind("instrument", "https://example.org/custom#")
        attributes = {"reading": "existing scientific data"}
        key = _rdf_statement_key(graph, predicate, attributes)
        self.assertEqual(key, "reading_2")
        attributes[key] = "first statement"
        self.assertEqual(
            _rdf_statement_key(graph, predicate, attributes),
            "reading_3",
        )
        unknown = _rdf_statement_key(graph, URIRef("https://unregistered.example/#reading"), {})
        self.assertEqual(unknown, "reading")
        self.assertEqual(_rdf_statement_key(graph, DCTERMS.title, {}), "title")
        self.assertEqual(_rdf_statement_key(graph, DCTERMS.title, {"title": "Keep"}), "title_2")

    def test_profile_urns_survive_toolbox_round_trip(self):
        predicate = "urn:qa:reference"
        value = "urn:qa:instrument:123"
        snapshot = CatalogService(self.settings, self.service.repository).publish(
            {
                "label": "URN test profile",
                "category": "Metadata",
                "kind": "group",
                "color": "blue",
                "icon": "metadata",
                "shape": "urn:qa:profile",
                "defaults": {"path": "/instrument", "reference": value},
                "mapping": {predicate: "reference"},
                "profile_ttl": f"""
                    @prefix sh: <http://www.w3.org/ns/shacl#> .
                    <urn:qa:profile> a sh:NodeShape ;
                        sh:targetClass <urn:qa:Instrument> ;
                        sh:property [ sh:path <{predicate}> ; sh:nodeKind sh:IRI ] .
                """,
            }
        )
        design = {
            "nodes": [{"id": "instrument", "type": snapshot["id"], "config": snapshot["defaults"]}],
            "edges": [],
        }
        content = self.service.template(design)
        graph = self._toolbox_graph(content)
        self.assertIn((node_iri("instrument"), URIRef(predicate), URIRef(value)), graph)
        self.assertIn((node_iri("instrument"), RDF.type, URIRef("urn:qa:Instrument")), graph)
        report = self.service.validate(design, content)
        self.assertTrue(report["conforms"], report["issues"])

    def test_variable_shapes_use_actual_dimensions_without_private_attributes(self):
        design = self.service.normalize(self.design)
        content = self.service.data_file(design, {"csv_measurements": io.BytesIO(example_csv())})
        buffer = io.BytesIO(content)
        with h5py.File(buffer, "r+") as handle:
            for path in ("/data/time", "/data/pressure", "/data/sample"):
                del handle[path].attrs["designed_shape"]
            graph = rdf_from_hdf5(design, handle)
            self.assertIn((node_iri("pressure"), H5.shape, Literal("3")), graph)
        self.assertTrue(self.service.validate(design, buffer.getvalue())["conforms"])
        fixed = deepcopy(design)
        next(n for n in fixed["nodes"] if n["id"] == "pressure")["config"]["shape"] = "2"
        self.assertFalse(self.service.validate(fixed, buffer.getvalue())["conforms"])

    def test_csv_data_node_has_a_dataset_and_csv_distribution(self):
        graph = self.graph()
        data = node_iri("csv_measurements")
        distribution = URIRef(str(data) + "/distribution")
        self.assertIn((data, RDF.type, DCAT.Dataset), graph)
        self.assertIn((data, DCAT.distribution, distribution), graph)
        self.assertIn((distribution, RDF.type, DCAT.Distribution), graph)
        self.assertIn((distribution, DCAT.mediaType, CSV_MEDIA_TYPE), graph)
        self.assertIn((distribution, DCTERMS.title, Literal("measurements.csv")), graph)
        self.assertNotIn("München", self.service.rdf(self.design))
        self.assertFalse(
            list(graph.objects(distribution, DCAT.downloadURL)),
            "A local filename is not a download URL",
        )

    def test_validation_rejects_stale_rdf_metadata(self):
        content = io.BytesIO(self.service.template(self.design))
        with h5py.File(content, "r+") as handle:
            handle["/experiment/acquisition/daq_01"].attrs["system"] = "Actual logger"
        report = self.service.validate(self.design, content.getvalue())
        self.assertFalse(report["conforms"])
        self.assertTrue(any(i["layer"] == "RDF consistency" for i in report["issues"]))

    def test_unannotated_files_remain_validatable(self):
        content = io.BytesIO(self.service.template(self.design))
        with h5py.File(content, "r+") as handle:

            def remove_annotations(_, obj):
                for key in list(obj.attrs):
                    if key.startswith("RDF_") or key.startswith("rdf_statement_"):
                        del obj.attrs[key]

            handle.visititems(remove_annotations)
        self.assertTrue(self.service.validate(self.design, content.getvalue())["conforms"])

    def test_daq_is_equipment_used_by_an_acquisition_activity(self):
        graph = self.graph()
        data, daq = node_iri("csv_measurements"), node_iri("example_daq")
        activity = URIRef(str(data) + "/generation/example_daq")
        self.assertIn((data, PROV.wasGeneratedBy, activity), graph)
        self.assertIn((activity, RDF.type, PROV.Activity), graph)
        self.assertIn((activity, PROV.used, daq), graph)
        self.assertIn((daq, RDF.type, PROV.Entity), graph)
        self.assertNotIn((daq, RDF.type, PROV.Activity), graph)
        self.assertNotIn((data, PROV.wasGeneratedBy, daq), graph)

    def test_dataset_derivation_preserves_csv_column_mapping(self):
        graph = self.graph()
        data, target = node_iri("csv_measurements"), node_iri("pressure")
        activity = URIRef(str(target) + "/csv-import")
        self.assertIn((target, PROV.wasDerivedFrom, data), graph)
        self.assertIn((target, PROV.wasGeneratedBy, activity), graph)
        self.assertIn((activity, PROV.used, URIRef(str(data) + "/distribution")), graph)
        self.assertIn((activity, H5.csvColumnIndex, Literal(1, datatype=XSD.integer)), graph)
        self.assertIn((activity, H5.csvColumnName, Literal("pressure")), graph)
        self.assertIn((target, H5.path, Literal("/data/pressure")), graph)

    def test_forward_and_reverse_generation_have_the_same_rdf_meaning(self):
        reverse = deepcopy(self.design)
        edge = reverse["edges"][0]
        edge.update(source=edge["target"], target=edge["source"], relation="was_generated_by")
        self.assertTrue(isomorphic(self.graph(), self.graph(reverse)))

    def test_regular_relationships_and_bindings_round_trip_together(self):
        self.design["edges"].append(
            {
                "id": "related",
                "source": "csv_measurements",
                "target": "pressure",
                "relation": "related_to",
            }
        )
        saved = editable_blueprint(self.design, self.settings, self.service.repository)
        self.assertEqual(saved["edges"], self.design["edges"])
        self.assertIn(
            (node_iri("csv_measurements"), DCTERMS.relation, node_iri("pressure")),
            self.graph(saved),
        )
        self.assertTrue(self.service.validate_template(saved)["conforms"])

    def test_invalid_relationship_directions_and_column_mixing_are_rejected(self):
        for patch in [
            {"relation": "was_generated_by"},
            {"source": "csv_measurements", "target": "example_daq"},
            {"source": "csv_measurements", "target": "csv_measurements", "relation": "related_to"},
            {"column_index": 0},
            {"relation": {"bad": "value"}},
        ]:
            design = deepcopy(self.design)
            design["edges"][0].update(patch)
            with self.subTest(patch=patch), self.assertRaises(DesignError):
                self.service.rdf(design)

    def _toolbox_graph(self, content):
        import h5rdmtoolbox as h5tbx

        with tempfile.NamedTemporaryFile(suffix=".h5") as tmp:
            tmp.write(content)
            tmp.flush()
            raw = h5tbx.serialize(
                tmp.name,
                format="ttl",
                structural=False,
                contextual=True,
                file_uri="https://example.org/generated-file/",
            )
        graph = Graph().parse(data=raw, format="turtle")
        graph.remove((None, URIRef("https://schema.org/about"), None))
        # Toolbox 3 also describes the physical datasets under the file URI.
        # Compare the declared graph separately from these generated entities.
        file_prefix = "https://example.org/generated-file/"
        for subject in list(graph.subjects(RDF.type, PROV.Entity)):
            if str(subject).startswith(file_prefix):
                graph.remove((subject, RDF.type, PROV.Entity))
        return graph

    def _expected_hdf5_graph(self, content, design):
        graph = Graph().parse(data=self.service.rdf(design), format="turtle")
        with h5py.File(io.BytesIO(content), "r") as handle:
            graph += rdf_from_hdf5(design, handle)
        for predicate in STRUCTURAL_PREDICATES:
            graph.remove((None, predicate, None))
        return graph

    def test_template_and_populated_file_use_toolbox_rdf_annotations(self):
        design = self.service.normalize(self.design)
        template = self.service.template(design)
        content = self.service.data_file(design, {"csv_measurements": io.BytesIO(example_csv())})

        for exported in (template, content):
            with self.subTest(populated=exported is content):
                with h5py.File(io.BytesIO(exported), "r") as handle:
                    self.assertNotIn("metadata_ttl", handle["/__design__"])
                    self.assertIn("rdf_resources", handle["/__design__"])
                    self.assertIn("Declared", handle["/__design__"].attrs["metadata_note"])
                    self.assertNotIn("/csv_measurements", handle)
                    self.assertEqual(handle["/data/pressure"].attrs["title"], "Pressure")

                    def check_annotations(_, obj):
                        self.assertFalse(any(k.startswith("rdf_statement_") for k in obj.attrs))
                        predicates = json.loads(obj.attrs.get("RDF_PREDICATE", "{}"))
                        self.assertFalse(
                            set(predicates.values()) & set(map(str, STRUCTURAL_PREDICATES))
                        )

                    handle.visititems(check_annotations)
                self.assertTrue(
                    isomorphic(
                        self._expected_hdf5_graph(exported, design), self._toolbox_graph(exported)
                    )
                )

        with h5py.File(io.BytesIO(content), "r") as handle:
            self.assertEqual(handle["/data/pressure"][:].tolist(), [1.25, 2.5, 3.75])
        self.assertTrue(self.service.validate(self.design, content)["conforms"])
        # Previously generated files with the Turtle payload remain validatable.
        legacy = io.BytesIO(content)
        with h5py.File(legacy, "r+") as handle:
            handle["/__design__"].create_dataset(
                "metadata_ttl", data=self.service.rdf(self.design), dtype=h5py.string_dtype("utf-8")
            )
        self.assertTrue(self.service.validate(self.design, legacy.getvalue())["conforms"])

    def test_standalone_research_project_survives_toolbox_round_trip(self):
        project = next(n for n in self.design["nodes"] if n["type"] == "research_project")
        self.assertFalse(
            any(project["id"] in (e["source"], e["target"]) for e in self.design["edges"])
        )
        subject = node_iri(project["id"])
        m4i = "http://w3id.org/nfdi4ing/metadata4ing#"
        expected = {
            (subject, RDF.type, URIRef("https://schema.org/ResearchProject")),
            (
                subject,
                RDFS.label,
                Literal(project["config"]["project_name"], datatype=XSD.string),
            ),
            (
                subject,
                URIRef(m4i + "projectReferenceID"),
                Literal("CSV-DEMO-001", datatype=XSD.string),
            ),
            (subject, URIRef(m4i + "startOfProject"), Literal("2026-01-01", datatype=XSD.date)),
            (subject, URIRef(m4i + "endOfProject"), Literal("2026-12-31", datatype=XSD.date)),
        }
        isolated = {**self.design, "nodes": [deepcopy(project)], "edges": []}
        for design, files in (
            (self.design, None),
            (self.design, {"csv_measurements": io.BytesIO(example_csv())}),
            (isolated, None),
        ):
            with self.subTest(project_only=design is isolated, populated=files is not None):
                normalized = self.service.normalize(design)
                content = (
                    self.service.template(design)
                    if files is None
                    else self.service.data_file(design, files)
                )
                with h5py.File(io.BytesIO(content), "r") as handle:
                    group = handle[project["config"]["path"]]
                    self.assertIsInstance(group, h5py.Group)
                    self.assertEqual(group.attrs["project_reference_id"], "CSV-DEMO-001")
                    self.assertEqual(group.attrs["RDF_ID"], str(subject))
                    self.assertIn("RDF_PREDICATE", group.attrs)
                    self.assertIn("RDF_OBJECT", group.attrs)
                    self.assertEqual(group.attrs["projectReferenceID"], "CSV-DEMO-001")
                    self.assertEqual(group.attrs["startOfProject"], "2026-01-01")
                    self.assertFalse(
                        any(k.removeprefix("rdf_statement_").isdigit() for k in group.attrs)
                    )
                graph = self._toolbox_graph(content)
                for triple in expected:
                    self.assertIn(triple, graph)
                self.assertTrue(isomorphic(self._expected_hdf5_graph(content, normalized), graph))
                report = self.service.validate(design, content)
                self.assertTrue(report["conforms"], report["issues"])

        invalid = deepcopy(isolated)
        invalid["nodes"][0]["config"]["project_reference_id"] = ""
        self.assertFalse(self.service.validate_template(invalid)["conforms"])

    def test_metadata_endpoint_and_escaped_custom_relations(self):
        self.design["edges"].append(
            {
                "id": "custom",
                "source": "csv_measurements",
                "target": "pressure",
                "relation": "connected to / sample",
            }
        )
        graph = self.graph()
        self.assertIn(
            (
                node_iri("csv_measurements"),
                META["connected%20to%20%2F%20sample"],
                node_iri("pressure"),
            ),
            graph,
        )
        app = create_app(self.settings)
        with TestClient(app) as client:
            self.assertEqual(client.post("/api/export/rdf", json=self.design).status_code, 401)
            authenticated_client(client)
            response = client.post("/api/export/rdf", json=self.design)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertIn("text/turtle", response.headers["content-type"])
            self.assertIn("experiment.metadata.ttl", response.headers["content-disposition"])
            self.assertTrue(isomorphic(graph, Graph().parse(data=response.text, format="turtle")))
            self.assertEqual(response.headers["cache-control"], "no-store")
            bad = deepcopy(self.design)
            bad["edges"][0]["relation"] = []
            self.assertEqual(client.post("/api/export/rdf", json=bad).status_code, 422)

    def test_unconfigured_csv_sources_can_export_metadata_without_a_file(self):
        source = next(n for n in self.design["nodes"] if n["type"] == "csv_source")
        source["config"].update(columns=[], filename="")
        graph = self.graph()
        self.assertIn((node_iri(source["id"]), RDF.type, DCAT.Dataset), graph)
        self.assertTrue(self.service.validate_template(self.design)["conforms"])
