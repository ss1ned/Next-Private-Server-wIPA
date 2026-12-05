#import <Foundation/Foundation.h>
#import <CommonCrypto/CommonCryptor.h>
#include <Python.h>
#include <dispatch/dispatch.h>
#include <errno.h>
#include <netinet/in.h>
#include <string.h>
#include <sys/socket.h>
#include <unistd.h>

static const uint16_t NPSPort = 18083;
NSString *NPSPrepareLocalLogin(NSString *directory);

typedef struct {
    int listener;
    CFStringRef directory;
    CFStringRef password;
} NPSLaunchContext;

static PyObject *NPSAES(PyObject *self, PyObject *args) {
    int encrypt;
    Py_buffer key, iv, input;
    if (!PyArg_ParseTuple(args, "py*y*y*:aes_cbc", &encrypt, &key, &iv, &input)) {
        return NULL;
    }
    PyObject *result = NULL;
    if (key.len != kCCKeySizeAES128 || iv.len != kCCBlockSizeAES128) {
        PyErr_SetString(PyExc_ValueError, "NPS requires a 16-byte AES key and IV");
    } else {
        PyObject *buffer = PyBytes_FromStringAndSize(NULL, input.len + kCCBlockSizeAES128);
        if (buffer != NULL) {
            size_t written = 0;
            CCCryptorStatus status = CCCrypt(
                encrypt ? kCCEncrypt : kCCDecrypt, kCCAlgorithmAES, kCCOptionPKCS7Padding,
                key.buf, key.len, iv.buf, input.buf, input.len,
                PyBytes_AS_STRING(buffer), PyBytes_GET_SIZE(buffer), &written
            );
            if (status == kCCSuccess) {
                result = PyBytes_FromStringAndSize(PyBytes_AS_STRING(buffer), written);
            } else {
                PyErr_Format(PyExc_ValueError, "NPS AES operation failed (%d)", status);
            }
            Py_DECREF(buffer);
        }
    }
    PyBuffer_Release(&input);
    PyBuffer_Release(&iv);
    PyBuffer_Release(&key);
    return result;
}

static PyMethodDef NPSMethods[] = {
    {"aes_cbc", NPSAES, METH_VARARGS, NULL},
    {NULL, NULL, 0, NULL},
};

static struct PyModuleDef NPSModule = {
    PyModuleDef_HEAD_INIT, "_nps_ios", NULL, -1, NPSMethods,
};

static PyObject *NPSInitModule(void) {
    return PyModule_Create(&NPSModule);
}

static PyStatus NPSAddPath(PyConfig *config, NSString *path) {
    wchar_t *decoded = Py_DecodeLocale(path.fileSystemRepresentation, NULL);
    if (decoded == NULL) {
        return PyStatus_Error("Could not decode an embedded Python path");
    }
    PyStatus status = PyWideStringList_Append(&config->module_search_paths, decoded);
    PyMem_RawFree(decoded);
    return status;
}

static BOOL NPSStartPython(NSString *resources, NSString *executable) {
    NSString *python = [resources stringByAppendingPathComponent:@"python"];
    NSString *stdlib = [python stringByAppendingPathComponent:@"lib/python3.13"];
    NSArray<NSString *> *paths = @[
        stdlib,
        [stdlib stringByAppendingPathComponent:@"lib-dynload"],
        [resources stringByAppendingPathComponent:@"packages"],
        resources,
    ];
    PyConfig config;
    PyConfig_InitIsolatedConfig(&config);
    config.install_signal_handlers = 0;
    config.write_bytecode = 0;
    config.module_search_paths_set = 1;
    PyStatus status = PyConfig_SetBytesString(&config, &config.home, python.fileSystemRepresentation);
    if (!PyStatus_Exception(status)) {
        status = PyConfig_SetBytesString(&config, &config.executable, executable.fileSystemRepresentation);
    }
    for (NSString *path in paths) {
        if (PyStatus_Exception(status)) {
            break;
        }
        status = NPSAddPath(&config, path);
    }
    if (!PyStatus_Exception(status)) {
        status = Py_InitializeFromConfig(&config);
    }
    if (PyStatus_Exception(status)) {
        NSLog(@"NPS interpreter: %s", status.err_msg ?: "initialization failed");
    }
    PyConfig_Clear(&config);
    return !PyStatus_Exception(status);
}

static void NPSServe(void *context) {
    @autoreleasepool {
        NPSLaunchContext *launch = context;
        int listener = launch->listener;
        NSString *data = CFBridgingRelease(launch->directory);
        NSString *password = CFBridgingRelease(launch->password);
        free(launch);
        NSBundle *app = NSBundle.mainBundle;
        NSString *resources = [app.bundlePath stringByAppendingPathComponent:@"nps-runtime"];
        if (PyImport_AppendInittab("_nps_ios", NPSInitModule) != 0
            || !NPSStartPython(resources, app.executablePath)) {
            close(listener);
            return;
        }
        PyObject *module = PyImport_ImportModule("server");
        PyObject *result = module == NULL ? NULL : PyObject_CallMethod(
            module, "serve", "isss", listener, data.fileSystemRepresentation,
            resources.fileSystemRepresentation, password.UTF8String
        );
        if (result == NULL) {
            PyErr_Print();
            NSLog(@"NPS server stopped during initialization or execution");
        }
        Py_XDECREF(result);
        Py_XDECREF(module);
        Py_FinalizeEx();
    }
}

__attribute__((constructor))
static void NPSStart(void) {
    int listener = socket(AF_INET, SOCK_STREAM, 0);
    if (listener < 0) {
        return;
    }
    int reuse = 1;
    setsockopt(listener, SOL_SOCKET, SO_REUSEADDR, &reuse, sizeof(reuse));
    struct sockaddr_in address = {
        .sin_len = sizeof(address),
        .sin_family = AF_INET,
        .sin_port = htons(NPSPort),
        .sin_addr = {.s_addr = htonl(INADDR_LOOPBACK)},
    };
    if (bind(listener, (struct sockaddr *)&address, sizeof(address)) != 0
        || listen(listener, SOMAXCONN) != 0) {
        NSLog(@"NPS listener: %s", strerror(errno));
        close(listener);
        return;
    }
    @autoreleasepool {
        NSURL *support = [NSFileManager.defaultManager URLsForDirectory:NSApplicationSupportDirectory
                                                             inDomains:NSUserDomainMask].firstObject;
        NSString *directory = [[support URLByAppendingPathComponent:@"NPS" isDirectory:YES] path];
        NSString *password = directory == nil ? nil : NPSPrepareLocalLogin(directory);
        NPSLaunchContext *launch = password == nil ? NULL : calloc(1, sizeof(NPSLaunchContext));
        if (launch == NULL) {
            NSLog(@"NPS could not prepare its local profile");
            close(listener);
            return;
        }
        launch->listener = listener;
        launch->directory = CFBridgingRetain(directory);
        launch->password = CFBridgingRetain(password);
        dispatch_async_f(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), launch, NPSServe);
    }
}
