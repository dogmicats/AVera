// The current detail page receives v1 sources or legacy files with a role-scoped path.
export function filmSourceDisplay(source, file, isAdmin) {
  const path = isAdmin ? (source ? source.file_path : file?.path) : '';
  const filename = source ? source.filename : file?.path?.split(/[\\/]/).pop();
  return { label: path || filename || '已授权在线片源', copyPath: path || '' };
}
