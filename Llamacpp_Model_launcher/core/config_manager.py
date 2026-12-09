# core/config_manager.py

import configparser
import os


def new_parser():
    """A ConfigParser that takes values literally: a '%' in a path must not raise an
    interpolation error (the default BasicInterpolation treats '%' as syntax)."""
    return configparser.ConfigParser(interpolation=None)


class ConfigManager:
    """Manages loading and saving of the application configuration file (config.ini)."""

    def __init__(self, config_file='config.ini'):
        self.config_file = config_file

    def _read_existing(self):
        """The file as it is now (every section), or an empty parser."""
        config = new_parser()
        if os.path.exists(self.config_file):
            try:
                config.read(self.config_file, encoding='utf-8')
            except UnicodeDecodeError:
                # Written by an older build in the system code page.
                config = new_parser()
                config.read(self.config_file)
        return config

    def _write(self, config):
        with open(self.config_file, 'w', encoding='utf-8') as cf:
            config.write(cf)

    def load_config(self):
        """
        Loads the Llama.cpp directory and models file path from config.ini.
        If config.ini doesn't exist but config.ini.example does, copies it.
        Returns:
            A tuple (llamacpp_dir, models_file).
        """
        llamacpp_dir = ''
        models_file = ''
        if not os.path.exists(self.config_file):
            example = self.config_file + '.example'
            if os.path.exists(example):
                import shutil
                shutil.copy(example, self.config_file)
        config = self._read_existing()
        if 'Paths' in config:
            llamacpp_dir = config['Paths'].get('LlamaCppDir', '')
            models_file = config['Paths'].get('ModelsFile', '')
        return llamacpp_dir, models_file

    def save_config(self, llamacpp_dir, models_file):
        """
        Saves the given paths to the configuration file. Only [Paths] is updated:
        every other section (e.g. [Control] port) is kept as it is in the file.
        Args:
            llamacpp_dir (str): Path to the Llama.cpp directory.
            models_file (str): Path to the models command file.
        """
        config = self._read_existing()
        if 'Paths' not in config:
            config['Paths'] = {}
        config['Paths']['LlamaCppDir'] = llamacpp_dir
        config['Paths']['ModelsFile'] = models_file
        self._write(config)

    def get_config(self, key):
        """Get a single config value by key ('llamacppdir' or 'modelsfile')."""
        config = self._read_existing()
        if 'Paths' in config:
            if key.lower() == 'llamacppdir':
                return config['Paths'].get('LlamaCppDir', '')
            elif key.lower() == 'modelsfile':
                return config['Paths'].get('ModelsFile', '')
        return ''

    def set_config(self, key, value):
        """Set a single config value by key ('llamacppdir' or 'modelsfile')."""
        config = self._read_existing()
        if 'Paths' not in config:
            config['Paths'] = {}
        if key.lower() == 'llamacppdir':
            config['Paths']['LlamaCppDir'] = value
        elif key.lower() == 'modelsfile':
            config['Paths']['ModelsFile'] = value
        self._write(config)
