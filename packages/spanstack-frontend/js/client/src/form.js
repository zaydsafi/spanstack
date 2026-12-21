// Framework-free form state helper, shared by the React/Vue wrappers.

/**
 * Flatten a ValidationError (422) into { field: firstMessage }.
 * Returns {} for anything that is not a validation error.
 */
export function mapValidationErrors(error) {
  const fields = error?.fields ?? error?.errors;
  if (!fields || typeof fields !== 'object') return {};
  const mapped = {};
  for (const [field, messages] of Object.entries(fields)) {
    mapped[field] = Array.isArray(messages) ? String(messages[0] ?? '') : String(messages);
  }
  return mapped;
}

/**
 * createForm({ initialValues, onSubmit, validate? })
 *
 * State: values, errors ({field: message}), submitting, submitError.
 * handleChange accepts (name, value) or a DOM-like event
 * ({ target: { name, value, type, checked } }).
 * submit(event?) prevents default, runs validate(values) if given
 * (return {field: message} or throw), then onSubmit(values).
 * A thrown ValidationError is mapped into `errors` automatically;
 * any other error lands in `submitError` and is rethrown only when
 * options.rethrow is true.
 */
export function createForm(options = {}) {
  const initialValues = { ...(options.initialValues ?? {}) };
  const listeners = new Set();
  const form = {
    values: { ...initialValues },
    errors: {},
    submitting: false,
    submitError: null,
    touched: {},

    subscribe(listener) {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
    getState() {
      return {
        values: { ...form.values },
        errors: { ...form.errors },
        submitting: form.submitting,
        submitError: form.submitError,
        touched: { ...form.touched },
      };
    },
    setFieldValue(name, value) {
      form.values = { ...form.values, [name]: value };
      if (form.errors[name]) {
        const errors = { ...form.errors };
        delete errors[name];
        form.errors = errors;
      }
      emit();
    },
    setValues(values) {
      form.values = { ...form.values, ...values };
      emit();
    },
    setErrors(errors) {
      form.errors = { ...errors };
      emit();
    },
    handleChange(nameOrEvent, maybeValue) {
      if (nameOrEvent && typeof nameOrEvent === 'object' && nameOrEvent.target) {
        const { name, value, type, checked } = nameOrEvent.target;
        if (!name) return;
        form.touched = { ...form.touched, [name]: true };
        form.setFieldValue(name, type === 'checkbox' ? Boolean(checked) : value);
      } else {
        form.touched = { ...form.touched, [nameOrEvent]: true };
        form.setFieldValue(nameOrEvent, maybeValue);
      }
    },
    handleBlur(nameOrEvent) {
      const name =
        nameOrEvent && typeof nameOrEvent === 'object' ? nameOrEvent.target?.name : nameOrEvent;
      if (name) {
        form.touched = { ...form.touched, [name]: true };
        emit();
      }
    },
    reset(values) {
      form.values = { ...(values ?? initialValues) };
      form.errors = {};
      form.touched = {};
      form.submitError = null;
      form.submitting = false;
      emit();
    },
    async submit(event) {
      event?.preventDefault?.();
      if (form.submitting) return undefined;
      form.errors = {};
      form.submitError = null;
      if (typeof options.validate === 'function') {
        const validationErrors = (await options.validate({ ...form.values })) ?? {};
        if (Object.keys(validationErrors).length > 0) {
          form.errors = { ...validationErrors };
          emit();
          return undefined;
        }
      }
      form.submitting = true;
      emit();
      try {
        const result = await options.onSubmit({ ...form.values }, form);
        form.submitting = false;
        emit();
        return result;
      } catch (error) {
        form.submitting = false;
        const mapped = mapValidationErrors(error);
        if (Object.keys(mapped).length > 0) form.errors = mapped;
        else form.submitError = error;
        emit();
        if (options.rethrow) throw error;
        return undefined;
      }
    },
  };
  function emit() {
    const state = form.getState();
    for (const listener of [...listeners]) listener(state);
  }
  return form;
}
