# garmin-coach

Conexión propia con Garmin Connect, sin apps de pago.

- **Cada día a las 7:15 y a las 20:00** (hora de Madrid) GitHub Actions entra en Garmin Connect y guarda en `data/` el sueño, la VFC, el Body Battery, el estrés, la FC en reposo, el Training Readiness y las actividades de las últimas 4 semanas.
- **Los entrenos** de `plan/workouts.json` se suben a Garmin Connect y se programan en el calendario, así que aparecen en el reloj al sincronizar. Si se cambia un entreno, se borra y se vuelve a subir.

## Puesta en marcha

1. En el repo: *Settings → Secrets and variables → Actions → New repository secret*:
   - `GARMIN_EMAIL`: el email de tu cuenta Garmin
   - `GARMIN_PASSWORD`: la contraseña
2. *Actions → Garmin sync → Run workflow* para la primera ejecución.

Si tu cuenta Garmin tiene la verificación en dos pasos activada, el inicio de sesión automático no funcionará.

Usa la librería no oficial [python-garminconnect](https://github.com/cyberjunky/python-garminconnect): si Garmin cambia su web, puede dejar de funcionar hasta que la actualicen.
