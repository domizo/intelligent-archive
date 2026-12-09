use aiarc_intelligence::{Filters, SearchMode, SearchRequest};
use rmcp::handler::server::common::schema_for_type;
use rmcp::model::{Tool, ToolAnnotations};
use schemars::JsonSchema;
use serde::Deserialize;

#[derive(Deserialize, JsonSchema)]
#[serde(deny_unknown_fields)]
pub(crate) struct Empty {}

#[derive(Deserialize, JsonSchema)]
#[serde(deny_unknown_fields)]
pub(crate) struct ArchiveInput {
    #[serde(rename = "archive_id")]
    _archive_id: String,
}

#[derive(Deserialize, JsonSchema)]
#[serde(deny_unknown_fields)]
pub(crate) struct ListInput {
    #[serde(rename = "archive_id")]
    _archive_id: String,
    pub prefix: Option<String>,
    /// Opaque continuation returned for this archive and prefix.
    pub cursor: Option<String>,
    #[schemars(range(min = 1, max = 100))]
    pub limit: Option<usize>,
}

#[derive(Deserialize, JsonSchema)]
pub(crate) struct Target {
    /// Provide exactly one of file_id and archive-internal path.
    pub file_id: Option<u64>,
    pub path: Option<String>,
}

#[derive(Deserialize, JsonSchema)]
#[serde(deny_unknown_fields)]
pub(crate) struct FileInput {
    #[serde(rename = "archive_id")]
    _archive_id: String,
    #[serde(flatten)]
    pub target: Target,
}

#[derive(Deserialize, JsonSchema)]
#[serde(deny_unknown_fields)]
pub(crate) struct RangeInput {
    #[serde(rename = "archive_id")]
    _archive_id: String,
    #[serde(flatten)]
    pub target: Target,
    pub offset: u64,
    #[schemars(range(max = 262144))]
    pub length: u64,
}

#[derive(Deserialize, JsonSchema)]
#[serde(deny_unknown_fields)]
pub(crate) struct TextInput {
    #[serde(rename = "archive_id")]
    _archive_id: String,
    #[serde(flatten)]
    pub target: Target,
    /// Absolute original-file byte offset. Selects direct original text even with an index.
    pub offset: Option<u64>,
    #[schemars(range(min = 1, max = 65536))]
    pub max_bytes: Option<usize>,
    /// Indexed derived-text compatibility mode.
    pub segment_id: Option<String>,
    pub cursor: Option<usize>,
    #[schemars(range(min = 1, max = 65536))]
    pub limit: Option<usize>,
}

#[derive(Deserialize, JsonSchema)]
#[serde(deny_unknown_fields)]
pub(crate) struct PreviewInput {
    #[serde(rename = "archive_id")]
    _archive_id: String,
    #[serde(flatten)]
    pub target: Target,
    pub kind: Option<String>,
}

#[derive(Default, Deserialize, JsonSchema)]
#[serde(deny_unknown_fields)]
#[schemars(inline)]
struct FilterInput {
    prefix: Option<String>,
    extension: Option<String>,
    min_size: Option<u64>,
    max_size: Option<u64>,
}

#[derive(Deserialize, JsonSchema)]
#[serde(deny_unknown_fields)]
pub(crate) struct SearchInput {
    #[serde(rename = "archive_id")]
    _archive_id: String,
    query: String,
    /// metadata, literal, fulltext, semantic, hybrid or auto.
    #[schemars(with = "Option<String>")]
    mode: Option<SearchMode>,
    #[serde(default)]
    filters: FilterInput,
    #[schemars(range(min = 1, max = 50))]
    top_k: Option<usize>,
    #[serde(default)]
    allow_fallback: bool,
    /// Explicitly permit a bounded source scan for literal mode with a prefix or extension.
    #[serde(default)]
    pub allow_scan: bool,
}

impl SearchInput {
    pub fn request(self) -> SearchRequest {
        SearchRequest {
            query: self.query,
            mode: self.mode.unwrap_or(SearchMode::Auto),
            filters: Filters {
                prefix: self.filters.prefix,
                extension: self.filters.extension,
                min_size: self.filters.min_size,
                max_size: self.filters.max_size,
            },
            top_k: self.top_k.unwrap_or(10),
            allow_fallback: self.allow_fallback,
        }
    }
}

fn tool<T: JsonSchema + 'static>(name: &'static str, description: &'static str) -> Tool {
    Tool::new(name, description, schema_for_type::<T>()).with_annotations(
        ToolAnnotations::new()
            .read_only(true)
            .destructive(false)
            .idempotent(true)
            .open_world(false),
    )
}

pub(crate) fn definitions() -> Vec<Tool> {
    let mut tools = vec![
        tool::<Empty>(
            "list_archives",
            "List IDs and display names of the archives authorized at server startup.",
        ),
        tool::<ArchiveInput>(
            "inspect_archive",
            "Read structure-verified archive statistics and available context capabilities.",
        ),
        tool::<ArchiveInput>(
            "get_bootstrap",
            "Discover available operations, archive identity and entry points without reading original content.",
        ),
        tool::<ListInput>(
            "list_files",
            "List at most 100 entries under an archive-relative prefix. Continue with next_cursor.",
        ),
        tool::<FileInput>(
            "get_metadata",
            "Get original metadata by file_id or archive-relative path.",
        ),
        tool::<FileInput>(
            "get_summary",
            "Read an optional stored derived summary. Omit the file selector for archive summary availability.",
        ),
        tool::<SearchInput>(
            "search",
            "Search by metadata or saved index. For an original text scan on Basic use mode=literal, allow_scan=true and filters.prefix or filters.extension. The result includes the source file_id, byte locator and coverage.",
        ),
        tool::<TextInput>(
            "read_text",
            "Pass archive_id from list_archives and one file_id or path. To read original UTF-8, specify byte offset and max_bytes. An indexed archive also supports the derived segment_id/cursor/limit view.",
        ),
        tool::<RangeInput>(
            "read_range",
            "Read a verified original byte range, encoded in base64. Use a segment's byte locator for independent confirmation.",
        ),
        tool::<PreviewInput>(
            "get_preview",
            "Read a stored, validated preview as base64, or its unavailable state.",
        ),
    ];
    use serde_json::json;
    for tool in &mut tools {
        let schema = std::sync::Arc::make_mut(&mut tool.input_schema);
        match tool.name.as_ref() {
            "get_metadata" | "read_range" | "read_text" | "get_preview" => {
                schema.insert("oneOf".into(), json!([
                    {"required":["file_id"],"properties":{"file_id":{"type":"integer","minimum":1}}},
                    {"required":["path"],"properties":{"path":{"type":"string"}}}
                ]));
            }
            "get_summary" => {
                schema.insert("not".into(), json!({"required":["file_id","path"]}));
            }
            "search" => {
                schema.insert("allOf".into(), json!([{
                    "if":{"required":["mode","allow_scan"],"properties":{"mode":{"const":"literal"},"allow_scan":{"const":true}}},
                    "then":{"required":["filters"],"properties":{"filters":{"anyOf":[
                        {"required":["prefix"],"properties":{"prefix":{"type":"string","minLength":1}}},
                        {"required":["extension"],"properties":{"extension":{"type":"string","minLength":1}}}
                    ]}}}
                }]));
                schema.get_mut("properties").expect("tool properties")["mode"] = json!({"enum":[null,"auto","metadata","literal","fulltext","semantic","hybrid"]});
            }
            _ => {}
        }
    }
    // Reuse each tool's exact schema in the context-level adapter. A file
    // selector for L1 means stat; omitting it selects paged list.
    let levels = [
        ("L0", "get_bootstrap"),
        ("L1", "list_files"),
        ("L1", "get_metadata"),
        ("L2", "get_summary"),
        ("L3", "search"),
        ("L4", "read_text"),
        ("L5", "read_range"),
    ];
    let mut defs = serde_json::Map::new();
    let schemas: Vec<_> = levels
        .into_iter()
        .map(|(level, name)| {
            let tool = tools.iter().find(|tool| tool.name == name).unwrap();
            let mut schema = serde_json::Value::Object(tool.input_schema.as_ref().clone());
            if let Some(serde_json::Value::Object(nested)) =
                schema.as_object_mut().unwrap().remove("$defs")
            {
                defs.extend(nested);
            }
            schema["properties"]["level"] = serde_json::json!({"const":level});
            schema["required"]
                .as_array_mut()
                .expect("archive_id required")
                .push("level".into());
            schema
        })
        .collect();
    let mut context = tool::<ArchiveInput>(
        "get_context",
        "Read bounded context by level: L0 bootstrap, L1 metadata/list, L2 stored summary, L3 search, L4 original UTF-8, L5 original bytes.",
    );
    context.input_schema = std::sync::Arc::new(
        serde_json::json!({"type":"object","anyOf":schemas,"$defs":defs})
            .as_object()
            .expect("object")
            .clone(),
    );
    tools.push(context);
    tools
}
