// SPDX-License-Identifier: GPL-3.0-only
// Copyright (c) 2026 anDrop contributors

#import <Photos/Photos.h>
#import <CoreLocation/CoreLocation.h>

NS_ASSUME_NONNULL_BEGIN

// Match PhotoKit's legacy Objective-C block signature, including its Swift
// async importer. No method in this probe opens or changes a Photos library.
@interface PhotosImportQueueProbe : NSObject
- (void)performChanges:(dispatch_block_t)changes
    completionHandler:(void (^)(BOOL, NSError * _Nullable))completionHandler
    NS_SWIFT_ASYNC_THROWS_ON_FALSE(1);
+ (NSUInteger)transactionCount;
@end

@interface PhotosImportAssetProbe : NSObject
@property (nonatomic, strong, nullable) NSDate *creationDate;
@property (nonatomic, strong, nullable) CLLocation *location;
+ (BOOL)supportsAssetResourceTypes:(NSArray<NSNumber *> *)types;
+ (instancetype)creationRequestForAsset NS_SWIFT_NAME(forAsset());
+ (NSUInteger)resourceCount;
+ (NSTimeInterval)lastCreationTimestamp;
+ (CLLocationCoordinate2D)lastCoordinate;
- (void)addResourceWithType:(PHAssetResourceType)type
                   fileURL:(NSURL *)url
                   options:(PHAssetResourceCreationOptions *)options;
@end

NS_ASSUME_NONNULL_END
