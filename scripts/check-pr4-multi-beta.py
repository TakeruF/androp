#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Check an expanded anDrop PR4 Multi Beta app's packaging and isolation metadata."""

import argparse
import os
from pathlib import Path
import plistlib
import subprocess
from xml.parsers.expat import ExpatError


BUNDLE_ID = 'com.takeruf.anDrop.beta'
DISPLAY_NAME = 'anDrop Beta'
VERSION = '1.4.0'
BUILD = '14046'
URL_SCHEME = 'androp-beta'
DISPLAY_VERSION = f'{VERSION} PR4 Multi Beta ({BUILD})'


def read_plist(path, app):
    if not path.resolve().is_relative_to(app):
        raise ValueError(f'{path}: points outside the app bundle')
    try:
        content = path.read_bytes()
        try:
            result = plistlib.loads(content)
        except (ValueError, ExpatError):
            if path.suffix != '.strings':
                raise
            # macOS also accepts OpenStep .strings files. Convert in memory.
            xml = subprocess.run(['/usr/bin/plutil', '-convert', 'xml1', '-o', '-', '--', '-'],
                                 input=content, capture_output=True, check=True).stdout
            result = plistlib.loads(xml)
    except (OSError, ValueError, ExpatError, subprocess.CalledProcessError) as exc:
        raise ValueError(f'{path}: could not read property list ({exc})') from exc
    if not isinstance(result, dict):
        raise ValueError(f'{path}: expected a property list dictionary')
    return result


def check_keys(info, expected, path, errors):
    for key, value in expected.items():
        if info.get(key) != value:
            errors.append(f'{path}: {key} is {info.get(key)!r}, expected {value!r}')


def check_no_updater(info, path, errors):
    keys = sorted(key for key in info if key.startswith('SU'))
    if keys:
        errors.append(f'{path}: Sparkle metadata present ({", ".join(keys)})')


def check_bundle(bundle, app, identifier, package_type, errors):
    contents = bundle / 'Contents'
    plist_path = contents / 'Info.plist'
    info = read_plist(plist_path, app)
    expected = {
        'CFBundleIdentifier': identifier,
        'CFBundleDisplayName': DISPLAY_NAME,
        'CFBundleShortVersionString': VERSION,
        'CFBundleVersion': BUILD,
        'CFBundlePackageType': package_type,
    }
    if bundle == app:
        expected['anDropDisplayVersion'] = DISPLAY_VERSION
        expected['anDropShowSettingsOnLaunch'] = True
    check_keys(info, expected, plist_path, errors)
    check_no_updater(info, plist_path, errors)
    for path in (contents / 'Resources').glob('*.lproj/InfoPlist.strings'):
        localized = read_plist(path, app)
        check_keys(localized, {key: value for key, value in expected.items() if key in localized}, path, errors)
        check_no_updater(localized, path, errors)

    name = info.get('CFBundleExecutable')
    if not isinstance(name, str) or name in ('', '.', '..') or '/' in name or '\x00' in name:
        errors.append(f'{plist_path}: invalid CFBundleExecutable {name!r}')
        return info, None
    executable = contents / 'MacOS' / name
    if (not executable.resolve().is_relative_to(bundle) or not executable.is_file()
            or not os.access(executable, os.X_OK)):
        errors.append(f'{executable}: missing executable file inside the bundle')
    return info, executable


def check_urls(info, errors):
    declarations = info.get('CFBundleURLTypes')
    schemes = []
    if isinstance(declarations, list):
        for declaration in declarations:
            values = declaration.get('CFBundleURLSchemes') if isinstance(declaration, dict) else None
            if not isinstance(values, list) or not values or not all(isinstance(value, str) for value in values):
                errors.append('Host CFBundleURLTypes contains an invalid scheme declaration')
                return
            schemes.extend(values)
    if schemes != [URL_SCHEME]:
        errors.append(f'Host URL schemes are {schemes!r}, expected {[URL_SCHEME]!r}')


def check_services(app, info, errors):
    services = info.get('NSServices', [])
    if not isinstance(services, list):
        errors.append('Host NSServices must be a list')
        return
    if not services:
        errors.append('Host NSServices must contain the beta service')
        return
    localizations = {
        path: read_plist(path, app)
        for path in (app / 'Contents/Resources').glob('*.lproj/ServicesMenu.strings')
    }
    for index, service in enumerate(services, 1):
        port = service.get('NSPortName') if isinstance(service, dict) else None
        menu = service.get('NSMenuItem') if isinstance(service, dict) else None
        if port != DISPLAY_NAME:
            errors.append(f'Host service {index} NSPortName is {port!r}, expected {DISPLAY_NAME!r}')
        expected_title = f'Send Originals with {DISPLAY_NAME}'
        if not isinstance(menu, dict) or menu.get('default') != expected_title:
            errors.append(f'Host service {index} default menu title must be {expected_title!r}, found {menu!r}')
            continue
        for path, localized in localizations.items():
            for title in menu.values():
                if title in localized and (not isinstance(localized[title], str) or DISPLAY_NAME not in localized[title]):
                    errors.append(f'{path}: service title for {title!r} lacks the beta name')
        for locale in ('en', 'zh-Hans'):
            path = app / 'Contents/Resources' / f'{locale}.lproj' / 'ServicesMenu.strings'
            if path not in localizations or expected_title not in localizations[path]:
                errors.append(f'{path}: missing localized beta service title')


def check(app):
    app = app.resolve(strict=True)
    if app.suffix.lower() != '.app' or not app.is_dir():
        raise ValueError(f'{app}: expected an expanded .app directory')
    errors = []
    host_info, host_executable = check_bundle(app, app, BUNDLE_ID, 'APPL', errors)
    check_urls(host_info, errors)
    check_services(app, host_info, errors)

    extensions = sorted((app / 'Contents/PlugIns').glob('*.appex'))
    if len(extensions) != 1 or not extensions[0].is_dir() or extensions[0].is_symlink():
        raise ValueError(f'{app}: expected one embedded .appex in Contents/PlugIns, found {extensions!r}')
    extension = extensions[0]
    ext_info, ext_executable = check_bundle(extension, app, BUNDLE_ID + '.Share', 'XPC!', errors)
    declaration = ext_info.get('NSExtension')
    if (not isinstance(declaration, dict)
            or declaration.get('NSExtensionPointIdentifier') != 'com.apple.share-services'
            or declaration.get('NSExtensionPrincipalClass') != 'ShareViewController'):
        errors.append(f'{extension}: missing the ShareViewController share-services declaration')
    for key in ('CFBundleURLTypes', 'NSServices'):
        if ext_info.get(key, []) != []:
            errors.append(f'{extension}: unexpected {key} declaration')

    for path in app.rglob('*'):
        name = path.name.casefold()
        if name == 'container-migration.plist':
            errors.append(f'{path}: container migration manifest present')
        if (name in {'sparkle', 'sparkle.framework', 'libsparkle.dylib', 'autoupdate', 'updater.app'}
                or name.startswith('org.sparkle-project.')):
            errors.append(f'{path}: Sparkle component present')
    if errors:
        raise ValueError('\n'.join(errors))

    print(f'App {app}')
    print(f'  {DISPLAY_NAME} ({BUNDLE_ID}), {DISPLAY_VERSION}, URL scheme {URL_SCHEME}')
    print(f'  Executable {host_executable.relative_to(app)}')
    print(f'Share extension {extension.relative_to(app)}')
    print(f'  {DISPLAY_NAME} ({BUNDLE_ID}.Share), {VERSION} ({BUILD})')
    print(f'  Executable {ext_executable.relative_to(app)}')
    print('Services use the anDrop Beta name.')
    print('No Sparkle configuration, bundled updater or container migration manifest found.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('app', type=Path)
    try:
        check(parser.parse_args().app)
    except (OSError, RuntimeError, ValueError) as error:
        raise SystemExit(f'PR4 Multi Beta package check failed:\n{error}') from error
