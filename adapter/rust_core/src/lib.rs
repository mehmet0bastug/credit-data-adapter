//! Files in, COPY files and a report out. Network and database stay in Python.

pub mod category;
pub mod contract;
pub mod date;
pub mod field;
pub mod issues;
pub mod number;
pub mod process;
pub mod rate;
pub mod scan;

#[cfg(feature = "python")]
#[pyo3::pymodule]
mod rust_core {
    use pyo3::exceptions::PyRuntimeError;
    use pyo3::prelude::*;

    /// Request and report are JSON, see `process::Request` and `process::Report`.
    #[pyfunction]
    fn process(py: Python<'_>, request: &str) -> PyResult<String> {
        // Minutes of work on large files: release the GIL.
        let result = py.detach(|| {
            let request = serde_json::from_str(request).map_err(|e| e.to_string())?;
            let report = crate::process::process(&request)?;
            serde_json::to_string(&report).map_err(|e| e.to_string())
        });
        result.map_err(PyRuntimeError::new_err)
    }

    #[pyfunction]
    fn fold(value: &str) -> String {
        crate::category::fold(value)
    }
}
