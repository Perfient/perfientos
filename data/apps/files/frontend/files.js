// File Manager module & File Type Icon System
(function () {
    'use strict';

    if (typeof window !== 'undefined' && window.FILE_TYPE_MAP && window.getFileIconHtml) {
        return;
    }

const FILE_TYPE_MAP = {
    // Documents
    pdf: { type: 'pdf', label: 'PDF Document', color: '#dc2626', bg: '#fee2e2' },
    doc: { type: 'word', label: 'Word Document', color: '#2563eb', bg: '#eff6ff' },
    docx: { type: 'word', label: 'Word Document', color: '#2563eb', bg: '#eff6ff' },
    odt: { type: 'word', label: 'OpenDocument Text', color: '#2563eb', bg: '#eff6ff' },
    rtf: { type: 'word', label: 'Rich Text Document', color: '#2563eb', bg: '#eff6ff' },

    // Spreadsheets
    xls: { type: 'spreadsheet', label: 'Excel Spreadsheet', color: '#059669', bg: '#ecfdf5' },
    xlsx: { type: 'spreadsheet', label: 'Excel Spreadsheet', color: '#059669', bg: '#ecfdf5' },
    xlsm: { type: 'spreadsheet', label: 'Excel Spreadsheet', color: '#059669', bg: '#ecfdf5' },
    csv: { type: 'spreadsheet', label: 'CSV Spreadsheet', color: '#059669', bg: '#ecfdf5' },
    tsv: { type: 'spreadsheet', label: 'TSV Spreadsheet', color: '#059669', bg: '#ecfdf5' },
    ods: { type: 'spreadsheet', label: 'OpenDocument Spreadsheet', color: '#059669', bg: '#ecfdf5' },

    // Presentations
    ppt: { type: 'presentation', label: 'PowerPoint Presentation', color: '#ea580c', bg: '#fff7ed' },
    pptx: { type: 'presentation', label: 'PowerPoint Presentation', color: '#ea580c', bg: '#fff7ed' },
    odp: { type: 'presentation', label: 'OpenDocument Presentation', color: '#ea580c', bg: '#fff7ed' },
    key: { type: 'presentation', label: 'Keynote Presentation', color: '#ea580c', bg: '#fff7ed' },

    // Images
    jpg: { type: 'image', label: 'JPEG Image', color: '#7c3aed', bg: '#f3e8ff' },
    jpeg: { type: 'image', label: 'JPEG Image', color: '#7c3aed', bg: '#f3e8ff' },
    png: { type: 'image', label: 'PNG Image', color: '#7c3aed', bg: '#f3e8ff' },
    webp: { type: 'image', label: 'WebP Image', color: '#7c3aed', bg: '#f3e8ff' },
    gif: { type: 'image', label: 'GIF Image', color: '#7c3aed', bg: '#f3e8ff' },
    svg: { type: 'image', label: 'SVG Vector Image', color: '#7c3aed', bg: '#f3e8ff' },
    bmp: { type: 'image', label: 'Bitmap Image', color: '#7c3aed', bg: '#f3e8ff' },
    ico: { type: 'image', label: 'Icon Image', color: '#7c3aed', bg: '#f3e8ff' },
    tiff: { type: 'image', label: 'TIFF Image', color: '#7c3aed', bg: '#f3e8ff' },
    tif: { type: 'image', label: 'TIFF Image', color: '#7c3aed', bg: '#f3e8ff' },
    heic: { type: 'image', label: 'HEIC Image', color: '#7c3aed', bg: '#f3e8ff' },
    heif: { type: 'image', label: 'HEIF Image', color: '#7c3aed', bg: '#f3e8ff' },
    avif: { type: 'image', label: 'AVIF Image', color: '#7c3aed', bg: '#f3e8ff' },
    raw: { type: 'image', label: 'RAW Image', color: '#7c3aed', bg: '#f3e8ff' },

    // Video
    mp4: { type: 'video', label: 'MP4 Video', color: '#e11d48', bg: '#ffe4e6' },
    mov: { type: 'video', label: 'QuickTime Video', color: '#e11d48', bg: '#ffe4e6' },
    mpeg: { type: 'video', label: 'MPEG Video', color: '#e11d48', bg: '#ffe4e6' },
    mpg: { type: 'video', label: 'MPEG Video', color: '#e11d48', bg: '#ffe4e6' },
    webm: { type: 'video', label: 'WebM Video', color: '#e11d48', bg: '#ffe4e6' },
    mkv: { type: 'video', label: 'Matroska Video', color: '#e11d48', bg: '#ffe4e6' },
    avi: { type: 'video', label: 'AVI Video', color: '#e11d48', bg: '#ffe4e6' },
    m4v: { type: 'video', label: 'M4V Video', color: '#e11d48', bg: '#ffe4e6' },
    wmv: { type: 'video', label: 'WMV Video', color: '#e11d48', bg: '#ffe4e6' },
    flv: { type: 'video', label: 'Flash Video', color: '#e11d48', bg: '#ffe4e6' },

    // Audio
    mp3: { type: 'audio', label: 'MP3 Audio', color: '#d97706', bg: '#fef3c7' },
    wav: { type: 'audio', label: 'WAV Audio', color: '#d97706', bg: '#fef3c7' },
    m4a: { type: 'audio', label: 'M4A Audio', color: '#d97706', bg: '#fef3c7' },
    aac: { type: 'audio', label: 'AAC Audio', color: '#d97706', bg: '#fef3c7' },
    flac: { type: 'audio', label: 'FLAC Audio', color: '#d97706', bg: '#fef3c7' },
    ogg: { type: 'audio', label: 'Ogg Audio', color: '#d97706', bg: '#fef3c7' },
    wma: { type: 'audio', label: 'WMA Audio', color: '#d97706', bg: '#fef3c7' },
    opus: { type: 'audio', label: 'Opus Audio', color: '#d97706', bg: '#fef3c7' },

    // Code & Scripts
    py: { type: 'code', label: 'Python Script', color: '#0284c7', bg: '#f0f9ff' },
    pyw: { type: 'code', label: 'Python Script', color: '#0284c7', bg: '#f0f9ff' },
    ipynb: { type: 'code', label: 'Jupyter Notebook', color: '#0284c7', bg: '#f0f9ff' },
    js: { type: 'code', label: 'JavaScript Source', color: '#0284c7', bg: '#f0f9ff' },
    mjs: { type: 'code', label: 'JavaScript Module', color: '#0284c7', bg: '#f0f9ff' },
    cjs: { type: 'code', label: 'CommonJS Source', color: '#0284c7', bg: '#f0f9ff' },
    ts: { type: 'code', label: 'TypeScript Source', color: '#0284c7', bg: '#f0f9ff' },
    jsx: { type: 'code', label: 'React JSX Source', color: '#0284c7', bg: '#f0f9ff' },
    tsx: { type: 'code', label: 'React TSX Source', color: '#0284c7', bg: '#f0f9ff' },
    html: { type: 'code', label: 'HTML Document', color: '#0284c7', bg: '#f0f9ff' },
    htm: { type: 'code', label: 'HTML Document', color: '#0284c7', bg: '#f0f9ff' },
    css: { type: 'code', label: 'CSS Stylesheet', color: '#0284c7', bg: '#f0f9ff' },
    scss: { type: 'code', label: 'Sass Stylesheet', color: '#0284c7', bg: '#f0f9ff' },
    sass: { type: 'code', label: 'Sass Stylesheet', color: '#0284c7', bg: '#f0f9ff' },
    less: { type: 'code', label: 'Less Stylesheet', color: '#0284c7', bg: '#f0f9ff' },
    c: { type: 'code', label: 'C Source Code', color: '#0284c7', bg: '#f0f9ff' },
    cpp: { type: 'code', label: 'C++ Source Code', color: '#0284c7', bg: '#f0f9ff' },
    cc: { type: 'code', label: 'C++ Source Code', color: '#0284c7', bg: '#f0f9ff' },
    h: { type: 'code', label: 'C/C++ Header', color: '#0284c7', bg: '#f0f9ff' },
    hpp: { type: 'code', label: 'C++ Header', color: '#0284c7', bg: '#f0f9ff' },
    rs: { type: 'code', label: 'Rust Source Code', color: '#0284c7', bg: '#f0f9ff' },
    go: { type: 'code', label: 'Go Source Code', color: '#0284c7', bg: '#f0f9ff' },
    java: { type: 'code', label: 'Java Source Code', color: '#0284c7', bg: '#f0f9ff' },
    php: { type: 'code', label: 'PHP Script', color: '#0284c7', bg: '#f0f9ff' },
    rb: { type: 'code', label: 'Ruby Script', color: '#0284c7', bg: '#f0f9ff' },
    swift: { type: 'code', label: 'Swift Source Code', color: '#0284c7', bg: '#f0f9ff' },
    kt: { type: 'code', label: 'Kotlin Source Code', color: '#0284c7', bg: '#f0f9ff' },
    sql: { type: 'code', label: 'SQL Query File', color: '#0284c7', bg: '#f0f9ff' },
    sh: { type: 'code', label: 'Shell Script', color: '#0284c7', bg: '#f0f9ff' },
    bash: { type: 'code', label: 'Bash Script', color: '#0284c7', bg: '#f0f9ff' },
    zsh: { type: 'code', label: 'Zsh Script', color: '#0284c7', bg: '#f0f9ff' },
    bat: { type: 'code', label: 'Batch Script', color: '#0284c7', bg: '#f0f9ff' },
    ps1: { type: 'code', label: 'PowerShell Script', color: '#0284c7', bg: '#f0f9ff' },

    // Data & Config
    json: { type: 'config', label: 'JSON Data', color: '#0f766e', bg: '#f0fdfa' },
    yaml: { type: 'config', label: 'YAML Configuration', color: '#0f766e', bg: '#f0fdfa' },
    yml: { type: 'config', label: 'YAML Configuration', color: '#0f766e', bg: '#f0fdfa' },
    toml: { type: 'config', label: 'TOML Configuration', color: '#0f766e', bg: '#f0fdfa' },
    xml: { type: 'config', label: 'XML Document', color: '#0f766e', bg: '#f0fdfa' },
    ini: { type: 'config', label: 'Configuration File', color: '#0f766e', bg: '#f0fdfa' },
    conf: { type: 'config', label: 'Configuration File', color: '#0f766e', bg: '#f0fdfa' },
    config: { type: 'config', label: 'Configuration File', color: '#0f766e', bg: '#f0fdfa' },
    env: { type: 'config', label: 'Environment File', color: '#0f766e', bg: '#f0fdfa' },

    // Text & Notes
    md: { type: 'text', label: 'Markdown Document', color: '#475569', bg: '#f8fafc' },
    markdown: { type: 'text', label: 'Markdown Document', color: '#475569', bg: '#f8fafc' },
    mdx: { type: 'text', label: 'MDX Document', color: '#475569', bg: '#f8fafc' },
    txt: { type: 'text', label: 'Text Document', color: '#475569', bg: '#f8fafc' },
    log: { type: 'text', label: 'Log File', color: '#475569', bg: '#f8fafc' },
    rst: { type: 'text', label: 'reStructuredText', color: '#475569', bg: '#f8fafc' },

    // Archives
    zip: { type: 'archive', label: 'Zip Archive', color: '#ca8a04', bg: '#fefce8' },
    tar: { type: 'archive', label: 'Tar Archive', color: '#ca8a04', bg: '#fefce8' },
    gz: { type: 'archive', label: 'Gzip Archive', color: '#ca8a04', bg: '#fefce8' },
    tgz: { type: 'archive', label: 'Tarball Archive', color: '#ca8a04', bg: '#fefce8' },
    '7z': { type: 'archive', label: '7-Zip Archive', color: '#ca8a04', bg: '#fefce8' },
    rar: { type: 'archive', label: 'RAR Archive', color: '#ca8a04', bg: '#fefce8' },
    bz2: { type: 'archive', label: 'Bzip2 Archive', color: '#ca8a04', bg: '#fefce8' },
    xz: { type: 'archive', label: 'XZ Archive', color: '#ca8a04', bg: '#fefce8' },

    // Ebooks
    epub: { type: 'ebook', label: 'ePub Book', color: '#854d0e', bg: '#fef9c3' },
    mobi: { type: 'ebook', label: 'Mobi Book', color: '#854d0e', bg: '#fef9c3' }
};

function getFileTypeInfo(name, kind, mimeType) {
    if (kind === 'folder') {
        return { type: 'folder', label: 'Folder', color: '#d97706', bg: '#fef3c7' };
    }
    const cleanName = (name || '').trim();
    const extMatch = cleanName.match(/\.([a-zA-Z0-9_-]+)$/);
    const ext = extMatch ? extMatch[1].toLowerCase() : '';
    if (ext && FILE_TYPE_MAP[ext]) {
        return FILE_TYPE_MAP[ext];
    }
    if (mimeType) {
        if (mimeType.startsWith('image/')) return { type: 'image', label: 'Image', color: '#7c3aed', bg: '#f3e8ff' };
        if (mimeType.startsWith('video/')) return { type: 'video', label: 'Video', color: '#e11d48', bg: '#ffe4e6' };
        if (mimeType.startsWith('audio/')) return { type: 'audio', label: 'Audio', color: '#d97706', bg: '#fef3c7' };
        if (mimeType === 'application/pdf') return { type: 'pdf', label: 'PDF Document', color: '#dc2626', bg: '#fee2e2' };
        if (mimeType.includes('zip') || mimeType.includes('tar') || mimeType.includes('compressed')) return { type: 'archive', label: 'Archive', color: '#ca8a04', bg: '#fefce8' };
        if (mimeType.startsWith('text/')) return { type: 'text', label: 'Text Document', color: '#475569', bg: '#f8fafc' };
    }
    return { type: 'generic', label: 'File', color: '#64748b', bg: '#f8fafc' };
}

function getFileIconSvg(info) {
    const type = info?.type || 'generic';
    switch (type) {
        case 'folder':
            return '<svg viewBox="0 0 24 24" width="20" height="20" fill="none" aria-hidden="true"><path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V7z" fill="#fef3c7" stroke="#d97706" stroke-width="1.8" stroke-linejoin="round"/></svg>';
        case 'pdf':
            return '<svg viewBox="0 0 24 24" width="20" height="20" fill="none" aria-hidden="true"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8l-6-6z" fill="#fee2e2" stroke="#dc2626" stroke-width="1.7"/><path d="M14 2v6h6" stroke="#dc2626" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"/><text x="12" y="17.5" font-size="6" font-weight="800" fill="#dc2626" text-anchor="middle" font-family="system-ui, -apple-system, sans-serif">PDF</text></svg>';
        case 'word':
            return '<svg viewBox="0 0 24 24" width="20" height="20" fill="none" aria-hidden="true"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8l-6-6z" fill="#eff6ff" stroke="#2563eb" stroke-width="1.7"/><path d="M14 2v6h6" stroke="#2563eb" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"/><path d="M8 13h8M8 16.5h6" stroke="#2563eb" stroke-width="1.7" stroke-linecap="round"/></svg>';
        case 'spreadsheet':
            return '<svg viewBox="0 0 24 24" width="20" height="20" fill="none" aria-hidden="true"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8l-6-6z" fill="#ecfdf5" stroke="#059669" stroke-width="1.7"/><path d="M14 2v6h6" stroke="#059669" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"/><path d="M8 13h8M8 17h8M12 13v7" stroke="#059669" stroke-width="1.5" stroke-linecap="round"/></svg>';
        case 'presentation':
            return '<svg viewBox="0 0 24 24" width="20" height="20" fill="none" aria-hidden="true"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8l-6-6z" fill="#fff7ed" stroke="#ea580c" stroke-width="1.7"/><path d="M14 2v6h6" stroke="#ea580c" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"/><path d="M8 17v-2m4 2v-4m4 2v-1" stroke="#ea580c" stroke-width="2" stroke-linecap="round"/></svg>';
        case 'image':
            return '<svg viewBox="0 0 24 24" width="20" height="20" fill="none" aria-hidden="true"><rect x="3" y="3" width="18" height="18" rx="3.5" fill="#f3e8ff" stroke="#7c3aed" stroke-width="1.7"/><circle cx="8.5" cy="8.5" r="1.5" fill="#7c3aed"/><path d="M21 15l-5-5L5 21" stroke="#7c3aed" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"/></svg>';
        case 'video':
            return '<svg viewBox="0 0 24 24" width="20" height="20" fill="none" aria-hidden="true"><rect x="2.5" y="4" width="19" height="16" rx="3.5" fill="#ffe4e6" stroke="#e11d48" stroke-width="1.7"/><path d="M10 8.5v7l6-3.5-6-3.5z" fill="#e11d48"/></svg>';
        case 'audio':
            return '<svg viewBox="0 0 24 24" width="20" height="20" fill="none" aria-hidden="true"><circle cx="12" cy="12" r="9" fill="#fef3c7" stroke="#d97706" stroke-width="1.7"/><path d="M9 16a2 2 0 1 0 0-4 2 2 0 0 0 0 4zm6-2a2 2 0 1 0 0-4 2 2 0 0 0 0 4z" fill="#d97706"/><path d="M11 14V8l6-2v6" stroke="#d97706" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"/></svg>';
        case 'code':
            return '<svg viewBox="0 0 24 24" width="20" height="20" fill="none" aria-hidden="true"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8l-6-6z" fill="#f0f9ff" stroke="#0284c7" stroke-width="1.7"/><path d="M14 2v6h6" stroke="#0284c7" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"/><path d="m9 13-2 2 2 2m6-4 2 2-2 2m-2-5-2 6" stroke="#0284c7" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/></svg>';
        case 'config':
            return '<svg viewBox="0 0 24 24" width="20" height="20" fill="none" aria-hidden="true"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8l-6-6z" fill="#f0fdfa" stroke="#0f766e" stroke-width="1.7"/><path d="M14 2v6h6" stroke="#0f766e" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"/><circle cx="12" cy="15" r="2" stroke="#0f766e" stroke-width="1.6"/><path d="M12 11.5v1m0 5v1m3.5-3.5h-1m-5 0h-1" stroke="#0f766e" stroke-width="1.6" stroke-linecap="round"/></svg>';
        case 'archive':
            return '<svg viewBox="0 0 24 24" width="20" height="20" fill="none" aria-hidden="true"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8l-6-6z" fill="#fefce8" stroke="#ca8a04" stroke-width="1.7"/><path d="M14 2v6h6" stroke="#ca8a04" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"/><path d="M11 11h2m-2 2h2m-2 2h2m-2 2h2" stroke="#ca8a04" stroke-width="1.6" stroke-linecap="round"/></svg>';
        case 'ebook':
            return '<svg viewBox="0 0 24 24" width="20" height="20" fill="none" aria-hidden="true"><path d="M4 19.5v-15A2.5 2.5 0 0 1 6.5 2H20v20H6.5a2.5 2.5 0 0 1-2.5-2.5z" fill="#fef9c3" stroke="#854d0e" stroke-width="1.7"/><path d="M6 6h10M6 10h10M6 14h6" stroke="#854d0e" stroke-width="1.5" stroke-linecap="round"/></svg>';
        case 'text':
            return '<svg viewBox="0 0 24 24" width="20" height="20" fill="none" aria-hidden="true"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8l-6-6z" fill="#f8fafc" stroke="#475569" stroke-width="1.7"/><path d="M14 2v6h6" stroke="#475569" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"/><path d="M8 13h8M8 16.5h8" stroke="#64748b" stroke-width="1.5" stroke-linecap="round"/></svg>';
        default:
            return '<svg viewBox="0 0 24 24" width="20" height="20" fill="none" aria-hidden="true"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8l-6-6z" fill="#f8fafc" stroke="#64748b" stroke-width="1.7"/><path d="M14 2v6h6" stroke="#64748b" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"/></svg>';
    }
}

function getFileIconHtml(item) {
    if (!item) return '';
    const kind = item.kind || (item.is_directory ? 'folder' : 'file');
    const name = item.name || item.filename || item.path || '';
    const mimeType = item.mime_type || item.mimetype || '';
    const info = getFileTypeInfo(name, kind, mimeType);
    const svg = getFileIconSvg(info);
    return `<span class="entry-icon file-type-${info.type}" title="${info.label}" aria-label="${info.label}">${svg}</span>`;
}

function getFileManagerFrame() {
    return document.getElementById('file-manager-frame');
}

function reloadFileManager() {
    const frame = getFileManagerFrame();
    if (frame) {
        frame.src = '/browse/';
    }
}

if (typeof window !== 'undefined') {
    window.FILE_TYPE_MAP = FILE_TYPE_MAP;
    window.getFileTypeInfo = getFileTypeInfo;
    window.getFileIconSvg = getFileIconSvg;
    window.getFileIconHtml = getFileIconHtml;
    window.getFileManagerFrame = getFileManagerFrame;
    window.reloadFileManager = reloadFileManager;
}
})();
