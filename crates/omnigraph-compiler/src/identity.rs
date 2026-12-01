//! A reference's identity (the GQ 3 RFC, section 2, `Order`): its type,
//! ordered by stable type id, then its id. The one rule every reader of an
//! identity takes it from: the tie rule's columns in the shaper, the
//! optimizer and the plan validator, `count(distinct …)`, a fusion's
//! targets and a `bm25` corpus's documents.
//!
//! The type part is present exactly when the column's static type spans
//! more than one node or edge type (a type spelled with its members joined
//! by `|`, an edge selection of several types today). A column of one type
//! is identified by its id alone, since every row holds that one type.

use crate::traversal::EDGE_TYPE_META;

/// The identity member that names a reference's type, ordered by its stable
/// type id where it orders identities.
pub const TYPE_MEMBER: &str = EDGE_TYPE_META;

/// The identity member that names a reference's id.
pub const ID_MEMBER: &str = "@id";

/// Whether a reference column whose static type is spelled `type_name`
/// spans more than one node or edge type.
pub fn spans_several_types(type_name: &str) -> bool {
    type_name.contains('|')
}

/// Whether the object a reference column returns (`return { $x }`, a
/// reference collected into a list or held in a record alike) carries the
/// member `@type`: exactly when the column's static type is not a single
/// node or edge type. The rule is the same for nodes and edges, and it reads
/// the declared type, never the rows or the schema's member set, so a
/// column's object has one shape whatever its rows hold.
pub fn object_carries_type(type_name: &str) -> bool {
    spans_several_types(type_name)
}

/// The members of a reference's identity, in the tie rule's order: its type
/// when its static type spans several types, then its id.
pub fn identity_members(spans_several_types: bool) -> &'static [&'static str] {
    if spans_several_types {
        &[TYPE_MEMBER, ID_MEMBER]
    } else {
        &[ID_MEMBER]
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// An object carries `@type` exactly when its static type spans several
    /// types, for nodes and edges alike.
    #[test]
    fn an_object_carries_its_type_exactly_when_its_static_type_spans_several() {
        assert!(!object_carries_type("Person"));
        assert!(!object_carries_type("Knows"));
        assert!(object_carries_type("Knows|Likes"));
    }

    /// One type: the id alone. Several: the type, then the id.
    #[test]
    fn an_identity_is_the_type_where_the_column_spans_several_then_the_id() {
        assert_eq!(identity_members(spans_several_types("Person")), ["@id"]);
        assert_eq!(
            identity_members(spans_several_types("Knows|Likes")),
            ["@type", "@id"]
        );
    }
}
