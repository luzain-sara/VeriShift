// Plain HTTP helper. It does not import 'vscode', so it can be tested with Node alone.

export type ApiErrorKind =
    | 'invalid-url'       // the configured address is not an http(s) URL
    | 'offline'           // no connection could be made
    | 'timeout'           // connected or connecting, but no complete answer in time
    | 'http'              // the server answered with an error status
    | 'invalid-response'; // the server answered, but not with what we expect

export class ApiError extends Error {
    constructor(
        readonly kind: ApiErrorKind,
        message: string,
        readonly status?: number
    ) {
        super(message);
        this.name = 'ApiError';
    }
}

/** Text that is safe to show to the user for any thrown value. */
export function errorMessage(error: unknown): string {
    return error instanceof Error ? error.message : String(error);
}

/** A few words that fit in the narrow sidebar; errorMessage has the details. */
export function errorTitle(error: unknown): string {
    if (error instanceof ApiError) {
        switch (error.kind) {
            case 'invalid-url': return 'Invalid backend address';
            case 'offline': return 'Backend not reachable';
            case 'timeout': return 'Backend not responding';
            case 'http': return `Backend error ${error.status}`;
            case 'invalid-response': return 'Unexpected backend response';
        }
    }
    return 'Unable to load';
}

export async function getJson(
    baseUrl: string,
    path: string,
    timeoutMs: number
): Promise<unknown> {
    if (!isHttpUrl(baseUrl)) {
        throw new ApiError(
            'invalid-url',
            `"${baseUrl}" is not a valid backend address. ` +
            'Check the verishift.apiBaseUrl setting.'
        );
    }

    // The signal covers the whole exchange, including reading the body.
    const signal = AbortSignal.timeout(timeoutMs);

    let response: Response;
    try {
        response = await fetch(`${baseUrl}${path}`, { signal });
    } catch (error) {
        throw connectionError(error, signal, baseUrl, timeoutMs);
    }

    let text: string;
    try {
        text = await response.text();
    } catch (error) {
        throw connectionError(error, signal, baseUrl, timeoutMs);
    }

    if (!response.ok) {
        const detail = errorDetail(text) || response.statusText;
        throw new ApiError(
            'http',
            `The backend returned ${response.status}` +
            (detail ? `: ${detail}` : ''),
            response.status
        );
    }

    try {
        return JSON.parse(text);
    } catch {
        throw new ApiError(
            'invalid-response',
            `${baseUrl} did not return JSON. Is it the VeriShift backend?`
        );
    }
}

function isHttpUrl(value: string): boolean {
    try {
        return ['http:', 'https:'].includes(new URL(value).protocol);
    } catch {
        return false;
    }
}

function connectionError(
    error: unknown,
    signal: AbortSignal,
    baseUrl: string,
    timeoutMs: number
): ApiError {
    if (signal.aborted) {
        return new ApiError(
            'timeout',
            `No answer from ${baseUrl} within ${timeoutMs / 1000} seconds.`
        );
    }

    // fetch reports only "fetch failed"; the real reason is in `cause`.
    const cause = (error as { cause?: { code?: string; message?: string } })
        ?.cause;
    const reason = cause?.code || cause?.message || errorMessage(error);

    return new ApiError(
        'offline',
        `Cannot reach the backend at ${baseUrl} (${reason}). Is it running?`
    );
}

/**
 * FastAPI errors look like {"detail": ...}, where detail is a string, a list of
 * {loc, msg} validation errors, or (v2 backend) an object with a message.
 */
function errorDetail(text: string): string {
    let detail: unknown;
    try {
        detail = (JSON.parse(text) as { detail?: unknown } | null)?.detail;
    } catch {
        return '';
    }

    if (typeof detail === 'string') {
        return detail;
    }
    if (Array.isArray(detail)) {
        return detail
            .map((item) => (item as { msg?: unknown } | null)?.msg)
            .filter((msg) => typeof msg === 'string')
            .join('; ');
    }

    const message = (detail as { message?: unknown } | null | undefined)
        ?.message;
    return typeof message === 'string' ? message : '';
}
