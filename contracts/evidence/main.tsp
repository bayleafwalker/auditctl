// The wire contract for audit evidence: what publishers write, what central ingest and
// its readers exchange, and the forms that old records have. auditctl owns these rules.
// docs/contracts/evidence-contract.md says what a schema cannot.
import "@typespec/http";
import "@typespec/json-schema";
import "@vuoro/contracts";
import "@vuoro/contracts/domain";
using TypeSpec.Http;
using TypeSpec.JsonSchema;
using Vuoro.Contracts;
using Vuoro.Contracts.Http;

@service(#{ title: "Audit evidence" })
@jsonSchema
namespace AuditEvidence {
  @minLength(1)
  scalar Text extends string;

  /** The form that every new event uses. The calendar is an owner rule. */
  @pattern("^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}([.][0-9]+)?Z(?![\\s\\S])")
  scalar NewTimestamp extends string;

  /** Any spelling a release admitted. The owner parses it; a digest covers it as written. */
  @pattern("Z(?![\\s\\S])")
  scalar RecordedTimestamp extends string;

  /** Releases up to 0.2.0 also admitted one trailing newline. */
  @pattern("^ad:[0-9A-HJKMNP-TV-Z]{26}\\n?(?![\\s\\S])")
  scalar RecordedEventId extends string;

  @pattern("^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}(?![\\s\\S])")
  scalar Uuid extends string;

  /** Position in one producer stream, or in the central ledger. */
  @minValue(1)
  scalar Position extends safeint;

  @minValue(0)
  scalar Count extends safeint;

  model JsonObject is Record<unknown>;

  /** What was observed, or what someone concluded. Neither changes work or grants an effect. */
  enum RecordClass { observation, decision }

  /** How the writer resolved its ledger. Local provenance: no payload or record digest covers it. */
  model ResolvedContext {
    repo_id: Text;
    repo_root: Text;
    artifacts_root: Text;
    published_from: Text;
    resolution_source: Text;
    /** Absent means live. */
    stream_class?: "live" | "fixture";
  }

  model Payload {
    summary: Text;
    detail: string | null;
    refs: string[];
    source: Text;
    metadata: JsonObject;
  }

  model EventFields<Id, Timestamp> {
    id: Id;
    ts: Timestamp;
    type: Text;
    actor: Text;
    summary: Text;
    detail?: string | null;
    refs: string[];
    source: Text;
    metadata: JsonObject;
    created_at: Timestamp;
    resolved_context?: ResolvedContext;
  }

  model EnvelopeFields<Id, Timestamp, Version> {
    event_id: Id;
    schema_version: Version;
    record_class: RecordClass;
    /** A UUID. Old records may use another spelling of it. */
    origin_stream_id: Text;
    origin_seq: Position;
    event_type: Text;
    runtime_session_id: string | null;
    occurred_at: Timestamp;
    basis_revision: string | null;
    correlation_id: string | null;
    causation_id: string | null;
    payload: Payload;
    payload_sha256: Values.Sha256Hex;
  }

  /** The line that `auditctl add` writes. */
  model PublishedEvent {
    ...EventFields<Identity.AuditctlEventId, NewTimestamp>;
    ...EnvelopeFields<Identity.AuditctlEventId, NewTimestamp, 1>;
  }

  /** A published line, sent for central ingest. Old spellings pass here so that a retry gets its receipt. */
  model SubmittedEvent {
    ...EventFields<RecordedEventId, RecordedTimestamp>;
    ...EnvelopeFields<RecordedEventId, RecordedTimestamp, 1>;
  }

  /** Any line with an envelope that a release admitted. Up to 0.2.0 that included `schema_version: true`. Unknown fields are kept. */
  model RecordedEventV1 {
    ...EventFields<RecordedEventId, RecordedTimestamp>;
    ...EnvelopeFields<RecordedEventId, RecordedTimestamp, 1 | true>;
    ...Record<unknown>;
  }

  /** A line from before the envelope. It has no version, position, class or digest. */
  model RecordedEventV0 {
    ...EventFields<RecordedEventId, RecordedTimestamp>;
    ...Record<unknown>;
  }

  model SubmitRequest { observation: SubmittedEvent; }

  model Receipt {
    receipt_id: Uuid;
    ingest_offset: Position;
    origin_stream_id: Uuid;
    origin_seq: Position;
    event_id: RecordedEventId;
    record_sha256: Values.Sha256Hex;
    first_received_at: RecordedTimestamp;
    last_seen_at: RecordedTimestamp;
    duplicate_count: Count;
    duplicate: boolean;
  }

  model SubmitResult { receipt: Receipt; }

  /** Exactly one of the two; the owner refuses anything else. The generator has no union bodies. */
  model ReceiptQuery {
    receipt_id?: string;
    event_id?: RecordedEventId;
  }

  /** `unknown`: this ledger has not received it. It does not say that nothing happened. */
  enum Knowledge { received, unknownValue: "unknown" }

  model ReceiptResult {
    receipt: Receipt | null;
    state: Knowledge;
  }

  model ObservationQuery {
    /** Absent means 0, the start of the ledger. */
    after_offset?: Count;
    /** Absent means 50. */
    @minValue(1)
    @maxValue(100)
    limit?: int32;
    event_type?: Text | null;
    origin_stream_id?: string | null;
  }

  /** An admitted record. Its times are instants; the authored spelling is in the producer's line. */
  model CentralObservation {
    ingest_offset: Position;
    origin_stream_id: Uuid;
    origin_seq: Position;
    event_id: RecordedEventId;
    schema_version: 1;
    record_class: RecordClass;
    event_type: Text;
    actor: Text;
    runtime_session_id: Text | null;
    occurred_at: RecordedTimestamp;
    basis_revision: Text | null;
    correlation_id: Text | null;
    causation_id: Text | null;
    payload: Payload;
    payload_sha256: Values.Sha256Hex;
    record_sha256: Values.Sha256Hex;
    producer_created_at: RecordedTimestamp;
    ingested_at: RecordedTimestamp;
    receipt_id: Uuid;
  }

  model ObservationPage {
    @maxItems(100)
    observations: CentralObservation[];
    /** Pass as `after_offset` for the next page. */
    watermark: Count;
    /** A page holds what was received. An empty page is not proof that nothing happened. */
    missing_observations: "unknown";
  }

  model StreamQuery { origin_stream_id: string; }

  model StreamStatus {
    origin_stream_id: string;
    /** 0 with state `unknown` means nothing was received, not that the stream is empty. */
    highest_contiguous_seq: Count;
    next_expected_seq: Position;
    state: Knowledge;
    /** Whether the producer recorded more than was received. */
    missing_observations: "unknown";
  }

  model CompatibilityQuery {}

  model Compatibility {
    schema: Text;
    domain_api_version: "audit/v1";
    installed_schema_version: safeint | null;
    minimum_schema_version: Position;
    maximum_schema_version: Position;
    current_role: Text;
    expected_role_kind: "runtime";
    configured_role: string | null;
    compatible: boolean;
    reasons: string[];
  }

  // Refusals. The message never quotes record content or what a database driver said.
  model KeyRequired { code: "audit-idempotency-key-required"; message: string; }
  model SubmitConflict {
    code: "audit-origin-sequence-gap" | "audit-observation-conflict";
    message: string;
  }
  model InvalidObservation { code: "audit-observation-invalid"; message: string; }
  model InvalidReceiptQuery { code: "audit-receipt-lookup-invalid"; message: string; }
  model InvalidRead { code: "audit-read-invalid"; message: string; }
  model InvalidStreamQuery { code: "audit-stream-status-invalid"; message: string; }
  /** Try again later or repair the deployment. A submission may have been stored: send the same record again. */
  model Unavailable {
    code: "audit-schema-incompatible" | "audit-database-unavailable";
    message: string;
  }

  @error model KeyRequiredResponse is JsonResponse<400, KeyRequired>;
  @error model SubmitConflictResponse is JsonResponse<409, SubmitConflict>;
  @error model InvalidObservationResponse is JsonResponse<422, InvalidObservation>;
  @error model InvalidReceiptQueryResponse is JsonResponse<422, InvalidReceiptQuery>;
  @error model InvalidReadResponse is JsonResponse<422, InvalidRead>;
  @error model InvalidStreamQueryResponse is JsonResponse<422, InvalidStreamQuery>;
  @error model UnavailableResponse is JsonResponse<503, Unavailable>;

  /** Names an artifact by content address and size. It never carries the content. */
  model ArtifactReference {
    artifact: Identity.ArtifactRef;
    byte_count: Count;
    media_type: Text | null;
    /** The reference is refused from this instant on. null means it does not expire. */
    expires_at: Values.UtcTimestamp | null;
  }

  model ExportedShard {
    @pattern("^events-[0-9]{4}-[0-9]{2}-[0-9]{2}[.]ndjson(?![\\s\\S])")
    name: string;
    byte_count: Count;
    line_count: Count;
    sha256: Values.Sha256Hex;
  }

  model StreamGap {
    origin_stream_id: Text;
    after: Count;
    before: Position;
  }

  /** The manifest of a directory that holds original shard bytes and the artifacts they cite. */
  model EvidenceExport {
    schema_version: "auditctl-evidence-export/v1";
    scope: Identity.Scope;
    shards: ExportedShard[];
    artifacts: ArtifactReference[];
    /** Cited by a record, not in this set. Unknown here, not absent everywhere. */
    unresolved_artifacts: Identity.ArtifactId[];
    stream_gaps: StreamGap[];
    missing_observations: "unknown";
  }

  // Paths are nominal: the service carries these operations in its own invocation
  // envelope, under the catalog names in auditctl/vuoro_adapter.py.
  @route("/audit.observation.submit") @post
  op submitObservation(@body input: SubmitRequest): JsonResponse<200, SubmitResult>
    | KeyRequiredResponse | SubmitConflictResponse | InvalidObservationResponse | UnavailableResponse;

  @route("/audit.receipt.lookup") @post
  op lookupReceipt(@body input: ReceiptQuery): JsonResponse<200, ReceiptResult>
    | InvalidReceiptQueryResponse | UnavailableResponse;

  @route("/audit.observation.list") @post
  op listObservations(@body input: ObservationQuery): JsonResponse<200, ObservationPage>
    | InvalidReadResponse | UnavailableResponse;

  @route("/audit.stream.status") @post
  op streamStatus(@body input: StreamQuery): JsonResponse<200, StreamStatus>
    | InvalidStreamQueryResponse | UnavailableResponse;

  @route("/audit.schema.compatibility") @post
  op schemaCompatibility(@body input: CompatibilityQuery): JsonResponse<200, Compatibility>
    | UnavailableResponse;
}
