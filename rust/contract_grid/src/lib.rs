//! One native call for the MDS650 historical option contract grid.
#![forbid(unsafe_code)]

use pyo3::intern;
use pyo3::prelude::*;
use pyo3::types::{PyBool, PyDate, PyDict, PyFloat, PyInt, PyList, PyString, PyTuple, PyType};

mod grid;

const INVALID_REQUEST: &str = "MASSIVE_CONTRACT_SELECTION_INPUT_INVALID";
const ID_CONFLICT: &str = "MASSIVE_CONTRACT_ID_CONFLICT";

pub(crate) struct CandidateFields<'py> {
    id: &'py Bound<'py, PyString>,
    underlying: &'py Bound<'py, PyString>,
    expiry: &'py Bound<'py, PyString>,
    strike: &'py Bound<'py, PyString>,
    side: &'py Bound<'py, PyString>,
}

impl<'py> CandidateFields<'py> {
    fn new(py: Python<'py>) -> Self {
        Self {
            id: intern!(py, "contract_id"),
            underlying: intern!(py, "underlying_ticker"),
            expiry: intern!(py, "expiry"),
            strike: intern!(py, "strike"),
            side: intern!(py, "option_type"),
        }
    }

    // Dataclass equality on a duplicate may call methods of subclassed field
    // values. Leave those rows to the Python fallback before testing equality.
    fn primitive_metadata(&self, candidate: &Bound<'py, PyAny>) -> bool {
        candidate
            .getattr(self.underlying)
            .is_ok_and(|value| value.is_exact_instance_of::<PyString>())
            && candidate
                .getattr(self.expiry)
                .is_ok_and(|value| value.is_exact_instance_of::<PyDate>())
            && candidate.getattr(self.strike).is_ok_and(|value| {
                value.is_exact_instance_of::<PyFloat>() || value.is_exact_instance_of::<PyInt>()
            })
            && candidate
                .getattr(self.side)
                .is_ok_and(|value| value.is_exact_instance_of::<PyString>())
    }
}

fn selector_error(error_type: &Bound<'_, PyType>, message: &'static str) -> PyErr {
    match error_type.call1((message,)) {
        Ok(value) => PyErr::from_value(value),
        Err(error) => error,
    }
}

pub(crate) fn primitive_number(value: &Bound<'_, PyAny>) -> PyResult<Option<f64>> {
    if let Ok(exact_float) = value.cast_exact::<PyFloat>() {
        return Ok(Some(exact_float.value()));
    }
    if value.is_exact_instance_of::<PyInt>() {
        return value.extract::<f64>().map(Some);
    }
    Ok(None)
}

fn deduplicate<'py>(
    candidates: impl Iterator<Item = Bound<'py, PyAny>>,
    candidate_type: &Bound<'py, PyType>,
    error_type: &Bound<'py, PyType>,
    fields: &CandidateFields<'py>,
) -> PyResult<Option<Bound<'py, PyDict>>> {
    let unique = PyDict::new(candidate_type.py());
    for candidate in candidates {
        if !candidate.get_type().is(candidate_type) {
            return Ok(None);
        }
        let Ok(contract_id) = candidate.getattr(fields.id) else {
            return Ok(None);
        };
        if !contract_id.is_exact_instance_of::<PyString>() {
            return Ok(None);
        }
        if let Some(prior) = unique.get_item(&contract_id)? {
            if !fields.primitive_metadata(&prior) || !fields.primitive_metadata(&candidate) {
                return Ok(None);
            }
            // Preserve Python's exact int/float equality for metadata, including
            // distinct integer values that round to the same binary64 value.
            if prior.ne(&candidate)? {
                return Err(selector_error(error_type, ID_CONFLICT));
            }
        }
        unique.set_item(contract_id, candidate)?;
    }
    Ok(Some(unique))
}

/// Return the selected row tuple, or None when this input needs the Python implementation.
#[pyfunction]
fn select_contract_grid<'py>(
    candidates: &Bound<'py, PyAny>,
    asset: &Bound<'py, PyAny>,
    as_of: &Bound<'py, PyAny>,
    spot: &Bound<'py, PyAny>,
    candidate_type: &Bound<'py, PyType>,
    selected_type: &Bound<'py, PyType>,
    error_type: &Bound<'py, PyType>,
) -> PyResult<Option<Bound<'py, PyTuple>>> {
    let Ok(asset) = asset.cast_exact::<PyString>() else {
        return Ok(None);
    };
    let py = asset.py();
    if !asset.as_any().is_truthy()?
        || !asset
            .as_any()
            .eq(asset.call_method0(intern!(py, "upper"))?)?
    {
        return Err(selector_error(error_type, INVALID_REQUEST));
    }
    let Ok(as_of) = as_of.cast_exact::<PyDate>() else {
        return Err(selector_error(error_type, INVALID_REQUEST));
    };
    if spot.is_exact_instance_of::<PyBool>() {
        return Err(selector_error(error_type, INVALID_REQUEST));
    }
    let Some(spot) = primitive_number(spot)? else {
        return Ok(None);
    };
    if !spot.is_finite() || spot <= 0.0 {
        return Err(selector_error(error_type, INVALID_REQUEST));
    }

    let fields = CandidateFields::new(py);
    let unique = if let Ok(exact_tuple) = candidates.cast_exact::<PyTuple>() {
        deduplicate(exact_tuple.iter(), candidate_type, error_type, &fields)?
    } else if let Ok(exact_list) = candidates.cast_exact::<PyList>() {
        deduplicate(exact_list.iter(), candidate_type, error_type, &fields)?
    } else {
        return Ok(None);
    };
    let Some(unique) = unique else {
        return Ok(None);
    };

    // The total rank ends with the distinct ID. Iteration order of unique rows
    // cannot change a winner. The fixed slots define the returned tuple order.
    grid::select(&unique, asset, as_of, spot, selected_type, &fields)
}

#[pymodule]
fn mds650_contract_grid_native(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add("SELECTOR_ABI", 1)?;
    module.add_function(wrap_pyfunction!(select_contract_grid, module)?)?;
    Ok(())
}
