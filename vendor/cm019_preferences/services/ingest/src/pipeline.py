"""Main ingest pipeline orchestration."""

import logging
import asyncio
from pathlib import Path
from typing import List, Optional, Dict, Any, AsyncIterator
from datetime import datetime
import uuid

from .config import settings
from .vectorizer import vectorizer
from .loaders import OxigraphLoader, QdrantLoader
from .loaders.qdrant_loader import (
    COMPARTMENT_AT_OR_ABOVE as QdrantLoader_COMPARTMENT_AT_OR_ABOVE,
)
from .filters import PreferenceFilter
from .minors import MinorsRegistry, MinorsRegistryError
from .parsers import (
    BaseParser,
    ParsedPreference,
    CSVParser,
    GoogleTakeoutParser,
    SpotifyParser,
    MetaParser,
    AmazonParser,
    LinkedInParser,
    RedditParser,
    AppleParser,
    AppleMusicLibraryParser,
    TwitterParser,
    YouTubeParser,
    eBayParser,
    TikTokParser,
    PinterestParser,
    UberParser,
    WhoopParser,
    DisneyPlusParser,
    WhatsAppParser,
    DiscordParser,
    NetflixParser,
    AppleTVParser,
    EmailParser,
    FoursquareParser,
    FoodEvidenceParser,
)
from .rml import RMLMapper

logger = logging.getLogger(__name__)


class IngestPipeline:
    """
    Main ingestion pipeline for processing data exports.

    Workflow:
    1. Detect source type and select parser
    2. Parse source data into preferences
    3. Generate embeddings for preferences
    4. Load RDF triples into Oxigraph
    5. Load vectors into Qdrant
    6. Emit events to Kafka (optional)
    """

    def __init__(self):
        """Initialize the pipeline."""
        self.oxigraph = OxigraphLoader()
        self.qdrant = QdrantLoader()
        self.rml_mapper = RMLMapper()

        # Available parsers (ordered from most specific to least specific)
        self.parsers: List[BaseParser] = [
            AppleMusicLibraryParser(),  # Hub's own Music library export - exact filename
            EmailParser(),  # Email preferences from CM021 - specific .jsonl format
            GoogleTakeoutParser(),
            SpotifyParser(),
            AmazonParser(),
            LinkedInParser(),
            RedditParser(),  # Before Meta - Reddit has specific file patterns
            AppleParser(),
            TwitterParser(),
            YouTubeParser(),
            eBayParser(),
            TikTokParser(),
            PinterestParser(),
            UberParser(),
            WhoopParser(),
            FoursquareParser(),  # Before Netflix - both may match venueRatings
            FoodEvidenceParser(),  # exact FDA extract names + *.mbox.txt only
            # AFTER AppleParser, deliberately, and the previous comment here
            # said the exact opposite. MEASURED on a real Apple Media Services
            # export: only TWO files are contested and Apple yields MORE on
            # both (462 vs 440, and 3167 vs 1082). Promoting AppleTV above
            # Apple to "let the tighter matcher win" costs 2,107 records.
            # Apple reads the same columns AppleTV expects plus rows it drops.
            # Cost of this order is provenance, not data: these records carry
            # source="apple". Pinned by tests/test_apple_is_registered_before_appletv.py.
            AppleTVParser(),
            NetflixParser(),  # Before Disney+ - both have ViewingActivity.csv
            DisneyPlusParser(),
            WhatsAppParser(),
            DiscordParser(),
            MetaParser(),
            CSVParser(),  # CSV last as fallback
        ]

        # Preference filter for low-value entries and deduplication
        self.filter = PreferenceFilter(enable_dedup=True)

        # Statistics
        self.stats = {
            "files_processed": 0,
            "preferences_created": 0,
            "preferences_filtered": 0,
            "preferences_date_excluded": 0,
            "triples_inserted": 0,
            "vectors_inserted": 0,
            "sources_excluded": 0,
            "errors": 0
        }

    async def initialize(self) -> bool:
        """Initialize connections and collections."""
        try:
            # Check Oxigraph health
            if not await self.oxigraph.health_check():
                logger.warning("Oxigraph not available")

            # Ensure Qdrant collection exists
            await self.qdrant.ensure_collection(dimension=vectorizer.dimension)

            logger.info("Ingest pipeline initialized")
            return True

        except Exception as e:
            logger.error(f"Failed to initialize pipeline: {e}")
            return False

    async def warm_existing_preferences(self, user_id: str) -> int:
        """
        Warm the filter cache with existing preferences from Qdrant.

        This enables incremental ingestion by loading existing preferences
        so new data can be merged with them (frequencies combined,
        cross-source reinforcement tracked).

        Args:
            user_id: User whose preferences to load

        Returns:
            Number of preferences loaded
        """
        logger.info(f"Warming preference cache from existing data for user {user_id}...")

        # Retrieve all existing preferences for user
        existing = await self.qdrant.get_all_for_user(user_id)

        # Warm the filter cache
        count = self.filter.warm_from_payloads(existing)

        logger.info(f"Loaded {count} existing preferences into cache")
        return count

    async def ingest_file(
        self,
        file_path: Path,
        user_id: str,
        compartment_level: Optional[int] = None,
        category: Optional[str] = None,
        batch_size: int = 32
    ) -> Dict[str, Any]:
        """
        Ingest a single file.

        Args:
            file_path: Path to file to ingest
            user_id: User ID to associate preferences with
            compartment_level: Default compartment level
            category: Default category for preferences
            batch_size: Batch size for processing

        Returns:
            Ingestion statistics
        """
        start_time = datetime.utcnow()
        result = {
            "file": str(file_path),
            "user_id": user_id,
            "preferences_created": 0,
            "preferences_filtered": 0,
            "preferences_date_excluded": 0,
            "triples_inserted": 0,
            "vectors_inserted": 0,
            "about_minor": 0,
            "minors_registry_unreadable": False,
            "errors": [],
            "duration_seconds": 0
        }

        # Find appropriate parser
        parser = self._get_parser(file_path)
        if not parser:
            result["errors"].append(f"No parser found for file: {file_path}")
            return result

        logger.info(f"Processing {file_path} with {parser.source_name} parser")

        # Process in batches
        batch: List[ParsedPreference] = []

        try:
            filtered_count = 0
            date_excluded_count = 0
            async for pref in parser.parse(
                file_path,
                default_compartment=(
                    compartment_level if compartment_level is not None
                    else settings.default_compartment
                ),
                default_category=category
            ):
                # Check date range exclusions first
                if settings.is_date_excluded(pref.source, pref.observed_at):
                    date_excluded_count += 1
                    continue

                # Apply filtering (low-value entries and deduplication)
                if not self.filter.should_include(pref):
                    filtered_count += 1
                    continue

                batch.append(pref)

                if len(batch) >= batch_size:
                    batch_result = await self._process_batch(batch, user_id)
                    result["preferences_created"] += batch_result["preferences"]
                    result["triples_inserted"] += batch_result["triples"]
                    result["vectors_inserted"] += batch_result["vectors"]
                    result["about_minor"] += batch_result.get("about_minor", 0)
                    result["minors_registry_unreadable"] |= bool(batch_result.get("minors_registry_unreadable"))
                    result["errors"].extend(batch_result["errors"])
                    batch = []

            # Process remaining batch
            if batch:
                batch_result = await self._process_batch(batch, user_id)
                result["preferences_created"] += batch_result["preferences"]
                result["triples_inserted"] += batch_result["triples"]
                result["vectors_inserted"] += batch_result["vectors"]
                result["about_minor"] += batch_result.get("about_minor", 0)
                result["minors_registry_unreadable"] |= bool(batch_result.get("minors_registry_unreadable"))
                result["errors"].extend(batch_result["errors"])

            result["preferences_filtered"] = filtered_count
            result["preferences_date_excluded"] = date_excluded_count

        except Exception as e:
            logger.error(f"Error processing file: {e}")
            result["errors"].append(str(e))

        result["duration_seconds"] = (datetime.utcnow() - start_time).total_seconds()

        # Update global stats
        self.stats["files_processed"] += 1
        self.stats["preferences_created"] += result["preferences_created"]
        self.stats["preferences_filtered"] += result["preferences_filtered"]
        self.stats["preferences_date_excluded"] += result["preferences_date_excluded"]
        self.stats["triples_inserted"] += result["triples_inserted"]
        self.stats["vectors_inserted"] += result["vectors_inserted"]
        self.stats["errors"] += len(result["errors"])

        # THE LINE A PERSON READS MUST BE ABLE TO SHOW THE DEFECT (#953). This
        # said "N preferences (M filtered, K date-excluded), T seconds" and
        # named the stores not at all, so a total graph-write failure produced a
        # completion line that looked entirely normal. The instrument could not
        # show it even in principle.
        logger.info(
            f"Completed {file_path}: {result['preferences_created']} preferences "
            f"({result['preferences_filtered']} filtered, {result['preferences_date_excluded']} date-excluded), "
            f"{result['triples_inserted']} triples, {result['vectors_inserted']} vectors, "
            f"{len(result['errors'])} store error(s), "
            f"{result['duration_seconds']:.2f}s"
        )

        return result

    async def ingest_file_with_aggregation(
        self,
        file_path: Path,
        user_id: str,
        compartment_level: Optional[int] = None,
        incremental: bool = False
    ) -> Dict[str, Any]:
        """
        Ingest a single file with two-phase frequency aggregation.

        This is the preferred method for large files (like email exports) where
        frequency aggregation and cross-source reinforcement are important.

        Phase 1: Parse all preferences, track frequencies in filter
        Phase 2: Get aggregated preferences with strength adjustments, then insert

        Args:
            file_path: Path to file to ingest
            user_id: User ID to associate preferences with
            compartment_level: Default compartment level
            incremental: Whether to merge with existing preferences (top-up mode)

        Returns:
            Ingestion statistics with frequency data
        """
        start_time = datetime.utcnow()
        result = {
            "file": str(file_path),
            "user_id": user_id,
            "preferences_created": 0,
            "preferences_filtered": 0,
            "preferences_date_excluded": 0,
            "preferences_capped": 0,
            "triples_inserted": 0,
            "vectors_inserted": 0,
            "about_minor": 0,
            "minors_registry_unreadable": False,
            "errors": [],
            "duration_seconds": 0,
            "frequency_stats": None,
            "warmed_from_db": 0
        }

        # Find appropriate parser
        parser = self._get_parser(file_path)
        if not parser:
            result["errors"].append(f"No parser found for file: {file_path}")
            return result

        logger.info(f"Processing {file_path} with {parser.source_name} parser (aggregation mode)")

        # Ensure filter is in aggregation mode
        self.filter = PreferenceFilter(enable_dedup=True, aggregate_frequency=True)

        # In incremental mode, warm the cache with existing preferences
        if incremental:
            warmed_count = await self.warm_existing_preferences(user_id)
            result["warmed_from_db"] = warmed_count

        # Phase 1: Parse all preferences, accumulate in filter
        logger.info("Phase 1: Parsing file for frequency aggregation...")
        low_value_filtered = 0
        dropped_category = 0
        date_excluded = 0

        try:
            async for pref in parser.parse(
                file_path,
                default_compartment=(
                    compartment_level if compartment_level is not None
                    else settings.default_compartment
                )
            ):
                # Check date range exclusions first
                if settings.is_date_excluded(pref.source, pref.observed_at):
                    date_excluded += 1
                    continue

                # Filter checks low-value and tracks frequency
                if self.filter.is_low_value(pref):
                    low_value_filtered += 1
                    continue

                # Drop policy-noise categories (e.g. FB reaction-owner names).
                # This path bypasses should_include, so the gate lives here too.
                if self.filter.is_dropped_category(pref):
                    dropped_category += 1
                    continue

                # is_duplicate tracks frequency in aggregation mode
                self.filter.is_duplicate(pref)

        except Exception as e:
            logger.error(f"Error parsing {file_path}: {e}")
            result["errors"].append(f"{file_path}: {e}")

        # Get aggregation stats
        filter_stats = self.filter.get_stats()
        result["preferences_filtered"] = (
            low_value_filtered + dropped_category + filter_stats.get("aggregated_count", 0)
        )
        result["preferences_date_excluded"] = date_excluded
        result["frequency_stats"] = filter_stats.get("frequency_distribution")

        # Phase 2: Get aggregated preferences and insert
        # In incremental mode, only insert modified preferences
        if incremental:
            aggregated_prefs = self.filter.get_modified_preferences()
            logger.info(f"Phase 2: Inserting {len(aggregated_prefs)} modified preferences (incremental mode)...")
        else:
            aggregated_prefs = self.filter.get_aggregated_preferences()
            logger.info(f"Phase 2: Inserting {filter_stats['unique_preferences']} unique preferences with frequency data...")

        # Per-source priority cap: stop one noisy export from crowding out
        # high-signal preferences from every other source. Trimmed rows are
        # logged (no silent truncation) -- see PreferenceFilter.cap_by_source.
        aggregated_prefs, capped_log = self.filter.cap_by_source(aggregated_prefs)
        result["preferences_capped"] = len(capped_log)
        aggregated_prefs, result["preferences_queued"] = self._queue_tail(aggregated_prefs, user_id)

        batch_size = 32
        for i in range(0, len(aggregated_prefs), batch_size):
            batch = aggregated_prefs[i:i + batch_size]
            batch_result = await self._process_batch(batch, user_id)
            result["preferences_created"] += batch_result["preferences"]
            result["triples_inserted"] += batch_result["triples"]
            result["vectors_inserted"] += batch_result["vectors"]
            result["about_minor"] += batch_result.get("about_minor", 0)
            result["minors_registry_unreadable"] |= bool(batch_result.get("minors_registry_unreadable"))
            result["errors"].extend(batch_result["errors"])

        result["duration_seconds"] = (datetime.utcnow() - start_time).total_seconds()

        # Same reason as the line in ingest_file (#953): this path sums the same
        # batch results and reported no store counts at all.
        logger.info(
            f"Aggregated ingestion complete: {result['preferences_created']} preferences, "
            f"{result['preferences_filtered']} filtered, {result['preferences_capped']} source-capped, "
            f"{result['preferences_date_excluded']} date-excluded, "
            f"{result['triples_inserted']} triples, {result['vectors_inserted']} vectors, "
            f"{len(result['errors'])} store error(s), "
            f"{result['duration_seconds']:.1f}s"
        )
        logger.info(f"Frequency distribution: {result['frequency_stats']}")

        return result

    async def ingest_directory(
        self,
        dir_path: Path,
        user_id: str,
        compartment_level: Optional[int] = None,
        recursive: bool = True,
        aggregate_frequency: bool = True,
        incremental: bool = False
    ) -> Dict[str, Any]:
        """
        Ingest all supported files in a directory.

        When aggregate_frequency is True (default), this uses a two-phase approach:
        1. Parse all files and collect preferences (no insertion yet)
        2. Aggregate frequencies across all files, then insert with strength adjusted

        This ensures that a song played 21 times across multiple export files
        gets proper frequency tracking.

        When incremental is True, existing preferences are loaded from Qdrant
        first, allowing new data to merge with existing data (frequencies combined,
        cross-source reinforcement tracked). This enables "top-up" ingestion
        without requiring full re-ingestion.

        Args:
            dir_path: Directory to process
            user_id: User ID
            compartment_level: Default compartment level
            recursive: Whether to process subdirectories
            aggregate_frequency: Whether to aggregate frequency across all files
            incremental: Whether to merge with existing preferences (top-up mode)

        Returns:
            Aggregated ingestion statistics
        """
        result = {
            "directory": str(dir_path),
            "files_processed": 0,
            "total_preferences": 0,
            "total_filtered": 0,
            "total_date_excluded": 0,
            "total_capped": 0,
            "total_triples": 0,
            "total_vectors": 0,
            "total_about_minor": 0,
            "minors_registry_unreadable": False,
            "file_results": [],
            "errors": [],
            "frequency_stats": None,
            "warmed_from_db": 0
        }

        # Find all files
        pattern = "**/*" if recursive else "*"
        files = [f for f in dir_path.glob(pattern) if f.is_file()]

        if aggregate_frequency:
            # Two-phase approach for proper frequency tracking
            result = await self._ingest_directory_with_aggregation(
                dir_path, files, user_id, compartment_level, result, incremental
            )
        else:
            # Original per-file approach
            for file_path in files:
                if file_path.name.startswith('.'):
                    continue
                if not self._get_parser(file_path):
                    continue

                file_result = await self.ingest_file(
                    file_path, user_id, compartment_level=compartment_level
                )

                result["files_processed"] += 1
                result["total_preferences"] += file_result["preferences_created"]
                result["total_filtered"] += file_result["preferences_filtered"]
                result["total_triples"] += file_result["triples_inserted"]
                result["total_vectors"] += file_result["vectors_inserted"]
                result["total_about_minor"] += file_result.get("about_minor", 0)
                result["minors_registry_unreadable"] |= bool(file_result.get("minors_registry_unreadable"))
                result["file_results"].append(file_result)
                result["errors"].extend(file_result["errors"])

        return result

    async def _ingest_directory_with_aggregation(
        self,
        dir_path: Path,
        files: List[Path],
        user_id: str,
        compartment_level: Optional[int],
        result: Dict[str, Any],
        incremental: bool = False
    ) -> Dict[str, Any]:
        """
        Two-phase ingestion with frequency aggregation.

        Phase 1: Parse all files, filter collects and counts preferences
        Phase 2: Get aggregated preferences and insert with frequency data

        When incremental is True, existing preferences are loaded first
        to enable merging with new data.
        """
        from datetime import datetime
        start_time = datetime.utcnow()

        # Ensure filter is in aggregation mode
        self.filter = PreferenceFilter(enable_dedup=True, aggregate_frequency=True)

        # In incremental mode, warm the cache with existing preferences
        if incremental:
            warmed_count = await self.warm_existing_preferences(user_id)
            result["warmed_from_db"] = warmed_count

        # Phase 1: Parse all files, accumulate in filter
        logger.info(f"Phase 1: Parsing {len(files)} files for frequency aggregation...")
        low_value_filtered = 0
        dropped_category = 0
        date_excluded = 0

        for file_path in files:
            if file_path.name.startswith('.'):
                continue

            parser = self._get_parser(file_path)
            if not parser:
                continue

            result["files_processed"] += 1

            try:
                async for pref in parser.parse(
                    file_path,
                    default_compartment=(
                        compartment_level if compartment_level is not None
                        else settings.default_compartment
                    )
                ):
                    # Check date range exclusions first
                    if settings.is_date_excluded(pref.source, pref.observed_at):
                        date_excluded += 1
                        continue

                    # Filter checks low-value and tracks frequency
                    if self.filter.is_low_value(pref):
                        low_value_filtered += 1
                        continue

                    # Drop policy-noise categories (e.g. FB reaction-owner names).
                    # This path bypasses should_include, so the gate lives here too.
                    if self.filter.is_dropped_category(pref):
                        dropped_category += 1
                        continue

                    # is_duplicate now tracks frequency in aggregation mode
                    self.filter.is_duplicate(pref)

            except Exception as e:
                logger.error(f"Error parsing {file_path}: {e}")
                result["errors"].append(f"{file_path}: {e}")

        # Get aggregation stats
        filter_stats = self.filter.get_stats()
        result["total_filtered"] = (
            low_value_filtered + dropped_category + filter_stats.get("aggregated_count", 0)
        )
        result["total_date_excluded"] = date_excluded
        result["frequency_stats"] = filter_stats.get("frequency_distribution")

        # Phase 2: Get aggregated preferences and insert
        # In incremental mode, only insert modified preferences (new or frequency increased)
        if incremental:
            aggregated_prefs = self.filter.get_modified_preferences()
            logger.info(f"Phase 2: Inserting {len(aggregated_prefs)} modified preferences (incremental mode)...")
        else:
            aggregated_prefs = self.filter.get_aggregated_preferences()
            logger.info(f"Phase 2: Inserting {filter_stats['unique_preferences']} unique preferences with frequency data...")

        # Per-source priority cap (see ingest_file_with_aggregation). This is the
        # path the installer takes (ingest_directory -> aggregation), so the cap
        # protects a real day-one import where one export dwarfs the rest.
        aggregated_prefs, capped_log = self.filter.cap_by_source(aggregated_prefs)
        result["total_capped"] = len(capped_log)
        aggregated_prefs, result["total_queued"] = self._queue_tail(aggregated_prefs, user_id)

        batch_size = 32

        for i in range(0, len(aggregated_prefs), batch_size):
            batch = aggregated_prefs[i:i + batch_size]
            batch_result = await self._process_batch(batch, user_id)
            result["total_preferences"] += batch_result["preferences"]
            result["total_triples"] += batch_result["triples"]
            result["total_vectors"] += batch_result["vectors"]
            result["total_about_minor"] += batch_result.get("about_minor", 0)
            result["minors_registry_unreadable"] |= bool(batch_result.get("minors_registry_unreadable"))
            result["errors"].extend(batch_result["errors"])

        duration = (datetime.utcnow() - start_time).total_seconds()
        logger.info(
            f"Aggregated ingestion complete: {result['total_preferences']} preferences, "
            f"{result['total_filtered']} filtered, {result['total_capped']} source-capped, "
            f"{result['total_date_excluded']} date-excluded, {duration:.1f}s"
        )
        logger.info(f"Frequency distribution: {result['frequency_stats']}")

        return result

    def _queue_tail(self, ranked, user_id):
        """CM051 #28: in the FOREGROUND (install), store the first N per source
        now and queue the rest for the background drain (tail_queue.py). Off
        unless the caller sets both env vars; a queue that cannot be written
        falls back to storing everything now, never to dropping."""
        from . import tail_queue
        limit, qdir = tail_queue.foreground_settings()
        if limit is None:
            return ranked, 0
        now, later = tail_queue.split_foreground(ranked, limit)
        if not later:
            return ranked, 0
        try:
            tail_queue.write_queue(qdir, later, user_id)
        except OSError as exc:
            logger.warning("Could not queue %d preference(s) for later (%s); storing them now.",
                           len(later), type(exc).__name__)
            return ranked, 0
        return now, len(later)

    async def _process_batch(
        self,
        preferences: List[ParsedPreference],
        user_id: str
    ) -> Dict[str, Any]:
        """Process a batch of preferences."""
        result = {
            "preferences": len(preferences),
            "triples": 0,
            "vectors": 0,
            "errors": []
        }

        if not preferences:
            return result

        # One node per preference id. The id is source|source_id (base.py
        # _derive_id), but the dedup filter keys on the normalised subject, so
        # two rows for one ASIN with differently-worded titles reach this batch
        # with the same id. Qdrant keeps the last payload per id; the graph
        # replace DELETEs the owned triples once and then INSERTs every block,
        # so both subjects survived on one node. Collapse here, last wins, to
        # match the Qdrant upsert, so the graph and the point hold the same value.
        by_id = {}
        for pref in preferences:
            by_id[pref.id] = pref
        if len(by_id) != len(preferences):
            result["same_id_collapsed"] = len(preferences) - len(by_id)
            preferences = list(by_id.values())
            result["preferences"] = len(preferences)

        # Minors: stored, never derived. Stamp extra.about_minor BEFORE anything is
        # written (Qdrant payload and the derive readers' filter both depend on it).
        # An owner registry that exists but cannot be read fails CLOSED by
        # stamping EVERY item about_minor (stored, never derived) and flagging
        # the batch, never by dropping the data.
        result["about_minor"] = 0
        try:
            registry = MinorsRegistry.load()
            result["about_minor"] = registry.stamp(preferences)
        except MinorsRegistryError as exc:
            logger.error("minors registry unreadable, every item in this batch is treated as about a minor: %s", exc)
            result["about_minor"] = MinorsRegistry.stamp_all(preferences)
            result["minors_registry_unreadable"] = True

        # Generate embeddings
        texts = [p.embedding_text for p in preferences]
        try:
            embeddings = vectorizer.embed_batch(texts)
        except Exception as e:
            logger.error(f"Embedding generation failed: {e}")
            result["errors"].append(f"Embedding error: {e}")
            embeddings = [[0.0] * vectorizer.dimension] * len(preferences)

        # Build RDF triples
        turtle_lines = [
            "@prefix pwg: <https://schema.ostler.ai/ontology#> .",
            "@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .",
            "@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .",
            ""
        ]

        for pref in preferences:
            turtle_lines.append(pref.to_turtle(user_id))
            turtle_lines.append("")

        turtle_content = "\n".join(turtle_lines)

        # Qdrant FIRST, and the graph mirror only after the points are in. The
        # vector is what every reader needs; writing the typed node first left a
        # preference in Oxigraph with no Qdrant point whenever the upsert failed
        # (returned False, or raised, and nothing rolled the graph back).
        # Ported from personal-world-graph #471 (d9797d88) onto this tree's
        # CM051 divergence (the #953 refusal-is-not-absence error entries).
        ids = [p.id for p in preferences]
        try:
            payloads = [p.to_payload(user_id) for p in preferences]
            success = await self.qdrant.upsert_vectors(
                vectors=embeddings,
                payloads=payloads,
                ids=ids
            )
            if success:
                result["vectors"] = len(preferences)
            else:
                # The SAME shape, in the function immediately below the one that
                # carried it. upsert_vectors is also -> bool and also returns
                # False rather than raising, so a failed vector write reported
                # vectors 0 with no error either. Two adjacent store writes with
                # one defect between them is why this is a caller problem and
                # not a loader problem: both loaders behave as documented.
                result["errors"].append(
                    f"Qdrant refused {len(preferences)} preference(s): upsert_vectors "
                    f"returned False, so NO vectors were written for this batch."
                )
        except Exception as e:
            logger.error(f"Qdrant insert failed: {e}")
            result["errors"].append(f"Qdrant error: {e}")

        if result["vectors"] != len(preferences):
            return result

        # Graph mirror: REPLACE each preference node's owned triples so a
        # re-ingest with a changed subject does not leave two values behind
        # (the Qdrant upsert already replaced its point's payload).
        # 🔴 A REFUSAL IS NOT AN ABSENCE (#953). The graph write returns False on
        # any non-2xx and logs the status itself; it does NOT raise. Recording
        # only on the exception left a refusal reporting triples 0 with errors
        # EMPTY, which is byte-identical to "this batch had nothing to write".
        #
        # MEASURED, two arms, one variable, nothing touching a real store:
        #   endpoint 500 -> {"preferences": 3, "triples": 0, "vectors": 3, "errors": []}
        #   endpoint 204 -> {"preferences": 3, "triples": 3, "vectors": 3, "errors": []}
        # The control writes 3, so the 0 means REFUSED rather than "the harness
        # never works". And vectors is 3 in BOTH arms, so a total graph-write
        # failure was reported as a healthy batch with a split brain underneath
        # it: Qdrant holds the preferences, Oxigraph does not, nothing says so.
        try:
            success = await self.oxigraph.replace_preference_triples(ids, turtle_content)
            if success:
                result["triples"] = len(preferences)
            else:
                # The loader already logged the status code. What was missing is
                # the entry in the structure the CALLER aggregates, because
                # ingest_file sums these into result["errors"] and the global
                # stats count that list.
                result["errors"].append(
                    f"Oxigraph refused {len(preferences)} preference(s): replace_preference_triples "
                    f"returned False, so NO triples were written for this batch. The status "
                    f"code is on the loader's own error line."
                )
        except Exception as e:
            logger.error(f"Oxigraph insert failed: {e}")
            result["errors"].append(f"Oxigraph error: {e}")

        return result

    def _get_parser(self, file_path: Path) -> Optional[BaseParser]:
        """Find a parser that can handle the given file.

        Respects settings.excluded_sources to skip certain source types.
        """
        for parser in self.parsers:
            if parser.can_parse(file_path):
                # Check if this source is excluded
                if parser.source_name.lower() in [s.lower() for s in settings.excluded_sources]:
                    logger.debug(f"Skipping {file_path}: source '{parser.source_name}' is excluded")
                    self.stats["sources_excluded"] += 1
                    return None
                return parser
        return None

    async def search_similar(
        self,
        query: str,
        user_id: str,
        compartment_level: int = 4,
        limit: int = 10,
        compartment_direction: str = QdrantLoader_COMPARTMENT_AT_OR_ABOVE,
    ) -> List[Dict[str, Any]]:
        """
        Search for similar preferences.

        Args:
            query: Search query text
            user_id: User to search for
            compartment_level: The compartment threshold. THIS IS NOT A
                MAXIMUM and this docstring used to say it was. With the
                default direction the search returns records AT OR ABOVE the
                level. On CM019's 0..6 map (L0Personal to L6Broadcast, low
                is private) that is the more PUBLIC half. So the default of 4
                selects levels 4, 5 and 6, which is where
                parsers/apple.py puts Apple Notes and Apple Health.
            limit: Max results
            compartment_direction: passed straight through to
                QdrantLoader.search(); see that method and the loader's module
                header for the scale and the two directions. Deliberately NOT
                exposed on the HTTP surface: flipping it is the privacy
                decision itself, not a per-request option.

        Returns:
            List of matching preferences with scores
        """
        # Generate query embedding
        query_vector = vectorizer.embed(query)

        # Search Qdrant
        results = await self.qdrant.search(
            vector=query_vector,
            limit=limit,
            compartment_level=compartment_level,
            user_id=user_id,
            compartment_direction=compartment_direction,
        )

        return results

    def get_stats(self) -> Dict[str, Any]:
        """Get pipeline statistics."""
        return {
            **self.stats,
            "filter_stats": self.filter.get_stats(),
            "vectorizer_dimension": vectorizer.dimension,
            "embedding_model": settings.embedding_model
        }

    def reset_filter(self):
        """Reset the filter state for a fresh ingestion run."""
        self.filter.reset()


# Global pipeline instance
pipeline = IngestPipeline()
