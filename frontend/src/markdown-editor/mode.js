export function modeAction(current, requested, ready) {
  if (requested === current) return "keep";
  return requested === "source" && !ready ? "wait" : "mount";
}

// Uma carga compartilhada pelos campos. O navegador também memoriza falhas de import()
// por URL, por isso cada nova tentativa recebe um endereço diferente.
export function sourceLoader(request) {
  let attempt = 0;
  let pending;
  return () => {
    pending ??= request(attempt++).catch(error => {
      pending = null;
      throw error;
    });
    return pending;
  };
}
